# -*- coding: utf-8 -*-
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestQuickProduction(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.uom_unit = cls.env.ref('uom.product_uom_unit')
        cls.warehouse = cls.env['stock.warehouse'].search(
            [('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.finished = cls.env['product.product'].create({
            'name': 'Quick Finished Product',
            'type': 'consu',
            'is_storable': True,
        })
        cls.component = cls.env['product.product'].create({
            'name': 'Quick Component A',
            'type': 'consu',
            'is_storable': True,
        })
        cls.component_b = cls.env['product.product'].create({
            'name': 'Quick Component B',
            'type': 'consu',
            'is_storable': True,
        })
        cls.bom = cls.env['mrp.bom'].create({
            'product_id': cls.finished.id,
            'product_tmpl_id': cls.finished.product_tmpl_id.id,
            'product_qty': 1.0,
            'product_uom_id': cls.uom_unit.id,
            'type': 'normal',
            'consumption': 'warning',
            'bom_line_ids': [
                Command.create({'product_id': cls.component.id, 'product_qty': 2.0}),
                Command.create({'product_id': cls.component_b.id, 'product_qty': 1.0}),
            ],
        })
        cls.env['stock.quant']._update_available_quantity(cls.component, cls.stock_location, 100)
        cls.env['stock.quant']._update_available_quantity(cls.component_b, cls.stock_location, 100)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _create_mo(self, product=None, bom=None, qty=5.0, confirm=True):
        form = Form(self.env['mrp.production'])
        form.product_id = product or self.finished
        form.bom_id = bom or self.bom
        form.product_qty = qty
        production = form.save()
        if confirm:
            production.action_confirm()
        return production

    def _quick_form(self, production):
        return Form(self.env['mrp.quick.production'].with_context(
            default_mrp_production_id=production.id))

    def _on_hand(self, product, location=None, lot=None):
        """Physical quantity in stock (reservations excluded)."""
        domain = [('product_id', '=', product.id), ('location_id', '=', (location or self.stock_location).id)]
        if lot:
            domain.append(('lot_id', '=', lot.id))
        return sum(self.env['stock.quant'].search(domain).mapped('quantity'))

    # ------------------------------------------------------------------
    # Tests
    # ------------------------------------------------------------------
    def test_full_production(self):
        production = self._create_mo(qty=5.0)
        self.assertEqual(production.state, 'confirmed')

        form = self._quick_form(production)
        self.assertEqual(form.qty_producing, 5.0, "the dialog should default to the remaining quantity")
        wizard = form.save()
        result = wizard.action_confirm()

        self.assertEqual(result['tag'], 'display_notification')
        self.assertEqual(production.state, 'done')
        self.assertEqual(production.qty_produced, 5.0)
        self.assertEqual(production.move_finished_ids.state, 'done')
        self.assertEqual(production.move_finished_ids.quantity, 5.0)
        self.assertEqual(production.move_raw_ids.mapped('state'), ['done', 'done'])
        self.assertEqual(self._on_hand(self.finished), 5.0)
        self.assertEqual(self._on_hand(self.component), 90.0)
        self.assertEqual(self._on_hand(self.component_b), 95.0)

    def test_partial_production_with_backorder(self):
        production = self._create_mo(qty=5.0)
        form = self._quick_form(production)
        form.qty_producing = 2.0
        preview = {values['product_id']: values['qty_to_consume']
                   for values in form.consumption_line_ids._records}
        self.assertEqual(preview.get(self.component.id), 4.0,
                         "the components preview should follow the quantity entered")
        self.assertEqual(preview.get(self.component_b.id), 2.0)
        wizard = form.save()
        self.assertTrue(wizard.create_backorder, "a backorder should be proposed by default")
        wizard.action_confirm()

        self.assertEqual(production.state, 'done')
        self.assertEqual(production.product_qty, 2.0)
        self.assertEqual(production.qty_produced, 2.0)
        backorders = production.production_group_id.production_ids - production
        self.assertEqual(len(backorders), 1, "one backorder should have been created")
        self.assertEqual(backorders.product_qty, 3.0)
        self.assertEqual(backorders.state, 'confirmed')
        self.assertEqual(self._on_hand(self.component), 96.0)
        self.assertEqual(self._on_hand(self.component_b), 98.0)
        self.assertEqual(self._on_hand(self.finished), 2.0)

    def test_partial_production_without_backorder(self):
        production = self._create_mo(qty=5.0)
        form = self._quick_form(production)
        form.qty_producing = 3.0
        form.create_backorder = False
        wizard = form.save()
        wizard.action_confirm()

        self.assertEqual(production.state, 'done')
        self.assertEqual(production.qty_produced, 3.0)
        self.assertFalse(production.production_group_id.production_ids - production,
                         "no backorder should have been created")
        self.assertEqual(self._on_hand(self.finished), 3.0)

    def test_scrap_with_reason(self):
        production = self._create_mo(qty=5.0)
        form = self._quick_form(production)
        with form.scrap_line_ids.edit(0) as line:
            self.assertEqual(line.product_id, self.component)
            line.scrap_qty = 1.0
            line.reason = "Broken during assembly"
        wizard = form.save()
        wizard.action_confirm()

        self.assertEqual(production.state, 'done')
        scraps = self.env['stock.scrap'].search([('production_id', '=', production.id)])
        self.assertEqual(len(scraps), 1)
        self.assertEqual(scraps.state, 'done')
        self.assertEqual(scraps.product_id, self.component)
        self.assertEqual(scraps.scrap_qty, 1.0)
        self.assertEqual(scraps.scrap_reason_tag_ids.name, "Broken during assembly")
        self.assertEqual(scraps.location_id, production.location_src_id)
        # 100 - 10 consumed - 1 scrapped
        self.assertEqual(self._on_hand(self.component), 89.0)
        self.assertEqual(production.scrap_count, 1)

    def test_scrap_finished_product(self):
        production = self._create_mo(qty=2.0)
        form = self._quick_form(production)
        with form.scrap_line_ids.edit(2) as line:  # components first, finished product last
            self.assertEqual(line.product_id, self.finished)
            line.scrap_qty = 1.0
            line.reason = "Damaged"
        wizard = form.save()
        wizard.action_confirm()

        scrap = self.env['stock.scrap'].search([('production_id', '=', production.id)])
        self.assertEqual(scrap.product_id, self.finished)
        self.assertEqual(scrap.location_id, production.location_dest_id)
        self.assertEqual(self._on_hand(self.finished), 1.0)

    def test_lot_tracked_finished_product(self):
        product = self.env['product.product'].create({
            'name': 'Quick Lot Product',
            'type': 'consu',
            'is_storable': True,
            'tracking': 'lot',
        })
        bom = self.env['mrp.bom'].create({
            'product_id': product.id,
            'product_tmpl_id': product.product_tmpl_id.id,
            'product_qty': 1.0,
            'product_uom_id': self.uom_unit.id,
            'type': 'normal',
            'bom_line_ids': [Command.create({'product_id': self.component.id, 'product_qty': 1.0})],
        })
        lot = self.env['stock.lot'].create({'name': 'LOT-QUICK-1', 'product_id': product.id})
        production = self._create_mo(product=product, bom=bom, qty=3.0)

        form = self._quick_form(production)
        form.lot_producing_ids.add(lot)
        form.qty_producing = 3.0
        wizard = form.save()
        wizard.action_confirm()

        self.assertEqual(production.state, 'done')
        finished_move = production.move_finished_ids
        self.assertEqual(finished_move.quantity, 3.0)
        self.assertEqual(finished_move.move_line_ids.lot_id, lot)
        self.assertEqual(self._on_hand(product, lot=lot), 3.0)

    def test_lot_tracked_without_lot_generates_one(self):
        product = self.env['product.product'].create({
            'name': 'Quick Lot Product Auto',
            'type': 'consu',
            'is_storable': True,
            'tracking': 'lot',
        })
        bom = self.env['mrp.bom'].create({
            'product_id': product.id,
            'product_tmpl_id': product.product_tmpl_id.id,
            'product_qty': 1.0,
            'product_uom_id': self.uom_unit.id,
            'type': 'normal',
            'bom_line_ids': [Command.create({'product_id': self.component.id, 'product_qty': 1.0})],
        })
        production = self._create_mo(product=product, bom=bom, qty=2.0)
        wizard = self._quick_form(production).save()
        wizard.action_confirm()

        self.assertEqual(production.state, 'done')
        self.assertEqual(len(production.lot_producing_ids), 1)
        self.assertTrue(production.move_finished_ids.move_line_ids.lot_id)

    def test_serial_tracked_finished_product(self):
        product = self.env['product.product'].create({
            'name': 'Quick Serial Product',
            'type': 'consu',
            'is_storable': True,
            'tracking': 'serial',
        })
        bom = self.env['mrp.bom'].create({
            'product_id': product.id,
            'product_tmpl_id': product.product_tmpl_id.id,
            'product_qty': 1.0,
            'product_uom_id': self.uom_unit.id,
            'type': 'normal',
            'bom_line_ids': [Command.create({'product_id': self.component.id, 'product_qty': 1.0})],
        })
        lots = self.env['stock.lot'].create([
            {'name': 'SN-QUICK-1', 'product_id': product.id},
            {'name': 'SN-QUICK-2', 'product_id': product.id},
        ])
        production = self._create_mo(product=product, bom=bom, qty=2.0)

        form = self._quick_form(production)
        for lot in lots:
            form.lot_producing_ids.add(lot)
        self.assertEqual(form.qty_producing, 2.0, "the quantity should follow the number of serial numbers")
        wizard = form.save()
        wizard.action_confirm()

        self.assertEqual(production.state, 'done')
        self.assertEqual(production.move_finished_ids.quantity, 2.0)
        self.assertEqual(production.move_finished_ids.move_line_ids.lot_id, lots)

    def test_serial_tracked_requires_serial_numbers(self):
        product = self.env['product.product'].create({
            'name': 'Quick Serial Product 2',
            'type': 'consu',
            'is_storable': True,
            'tracking': 'serial',
        })
        bom = self.env['mrp.bom'].create({
            'product_id': product.id,
            'product_tmpl_id': product.product_tmpl_id.id,
            'product_qty': 1.0,
            'product_uom_id': self.uom_unit.id,
            'type': 'normal',
            'bom_line_ids': [Command.create({'product_id': self.component.id, 'product_qty': 1.0})],
        })
        production = self._create_mo(product=product, bom=bom, qty=1.0)
        wizard = self._quick_form(production).save()
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertNotEqual(production.state, 'done')

    def test_cannot_produce_more_than_remaining(self):
        production = self._create_mo(qty=5.0)
        form = self._quick_form(production)
        form.qty_producing = 8.0
        wizard = form.save()
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertNotEqual(production.state, 'done')

    def test_cannot_produce_zero(self):
        production = self._create_mo(qty=5.0)
        form = self._quick_form(production)
        form.qty_producing = 0.0
        wizard = form.save()
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertNotEqual(production.state, 'done')

    def test_state_guard(self):
        draft = self._create_mo(qty=2.0, confirm=False)
        self.assertEqual(draft.state, 'draft')
        with self.assertRaises(UserError):
            draft.action_open_quick_production()

        production = self._create_mo(qty=2.0)
        self._quick_form(production).save().action_confirm()
        self.assertEqual(production.state, 'done')
        with self.assertRaises(UserError):
            production.action_open_quick_production()

        cancelled = self._create_mo(qty=2.0)
        cancelled.action_cancel()
        with self.assertRaises(UserError):
            cancelled.action_open_quick_production()

    def test_button_action_opens_dialog(self):
        production = self._create_mo(qty=2.0)
        action = production.action_open_quick_production()
        self.assertEqual(action['res_model'], 'mrp.quick.production')
        self.assertEqual(action['target'], 'new')
        self.assertEqual(action['context']['default_mrp_production_id'], production.id)
