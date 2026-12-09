# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command


class MrpQuickProduction(models.TransientModel):
    _name = 'mrp.quick.production'
    _description = 'Quick Production'

    mrp_production_id = fields.Many2one(
        'mrp.production', string='Manufacturing Order',
        required=True, ondelete='cascade', readonly=True)
    product_id = fields.Many2one(related='mrp_production_id.product_id', string='Product')
    product_uom_id = fields.Many2one(related='mrp_production_id.product_uom_id', string='Unit')
    product_tracking = fields.Selection(related='mrp_production_id.product_tracking')
    product_qty = fields.Float(
        related='mrp_production_id.product_qty', string='Quantity to Produce',
        digits='Product Unit')
    qty_produced = fields.Float(
        related='mrp_production_id.qty_produced', string='Already Produced',
        digits='Product Unit')
    remaining_qty = fields.Float(
        compute='_compute_remaining_qty', string='Remaining to Produce',
        digits='Product Unit')
    qty_producing = fields.Float(
        string='Quantity to Produce Now', digits='Product Unit',
        compute='_compute_qty_producing', store=True, readonly=False, precompute=True)
    remaining_after = fields.Float(
        compute='_compute_remaining_qty', string='Remaining After',
        digits='Product Unit')
    lot_producing_ids = fields.Many2many(
        'stock.lot', string='Lot/Serial Numbers',
        compute='_compute_lot_producing_ids', store=True, readonly=False)
    create_backorder = fields.Boolean(
        string='Create a Backorder for the Rest',
        compute='_compute_create_backorder', store=True, readonly=False, precompute=True)
    consumption_line_ids = fields.One2many(
        'mrp.quick.production.line', 'wizard_id', string='Components to Consume',
        compute='_compute_consumption_line_ids', store=True, precompute=True)
    scrap_line_ids = fields.One2many(
        'mrp.quick.production.scrap', 'wizard_id', string='Scrap')

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------
    @api.depends('mrp_production_id.product_qty', 'mrp_production_id.qty_produced', 'qty_producing')
    def _compute_remaining_qty(self):
        for wizard in self:
            production = wizard.mrp_production_id
            remaining = production.product_qty - production.qty_produced
            wizard.remaining_qty = remaining
            wizard.remaining_after = remaining - wizard.qty_producing

    @api.depends('mrp_production_id')
    def _compute_qty_producing(self):
        for wizard in self:
            production = wizard.mrp_production_id
            wizard.qty_producing = production.product_qty - production.qty_produced

    @api.depends('mrp_production_id')
    def _compute_create_backorder(self):
        for wizard in self:
            wizard.create_backorder = wizard.mrp_production_id.picking_type_id.create_backorder != 'never'

    @api.depends('mrp_production_id')
    def _compute_lot_producing_ids(self):
        for wizard in self:
            wizard.lot_producing_ids = wizard.mrp_production_id.lot_producing_ids

    @api.depends('mrp_production_id', 'qty_producing')
    def _compute_consumption_line_ids(self):
        Line = self.env['mrp.quick.production.line']
        for wizard in self:
            production = wizard.mrp_production_id
            commands = [Command.clear()]
            if production:
                commands += [
                    Command.create(values)
                    for values in production._get_quick_production_component_values(wizard.qty_producing)
                ]
            wizard.consumption_line_ids = commands

    # ------------------------------------------------------------------
    # Defaults / onchange
    # ------------------------------------------------------------------
    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        production_id = res.get('mrp_production_id') or self.env.context.get('default_mrp_production_id')
        if production_id:
            production = self.env['mrp.production'].browse(production_id)
            res['scrap_line_ids'] = [
                Command.create(values) for values in production._get_quick_scrap_line_values()
            ]
        return res

    @api.onchange('lot_producing_ids')
    def _onchange_lot_producing_ids(self):
        if self.mrp_production_id.product_tracking == 'serial':
            self.qty_producing = len(self.lot_producing_ids)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _get_scrap_reason_tag(self, name):
        name = (name or '').strip()
        if not name:
            return self.env['stock.scrap.reason.tag']
        tag = self.env['stock.scrap.reason.tag'].search([('name', '=ilike', name)], limit=1)
        return tag or self.env['stock.scrap.reason.tag'].create({'name': name})

    def _check_quantities(self, production):
        self.ensure_one()
        uom = production.product_uom_id
        if uom.compare(self.qty_producing, 0.0) <= 0:
            raise UserError(_("The quantity to produce must be greater than zero."))
        if uom.compare(self.qty_producing, self.remaining_qty) > 0:
            raise UserError(_(
                "You cannot produce more than the remaining quantity: %(remaining)s %(uom)s remaining on %(name)s.",
                remaining=uom.round(self.remaining_qty), uom=uom.name, name=production.name,
            ))
        lots = self.lot_producing_ids
        if production.product_tracking == 'serial':
            if not lots:
                raise UserError(_(
                    "The finished product %(product)s is tracked by serial number: "
                    "enter or select one serial number per unit produced.",
                    product=production.product_id.display_name,
                ))
            if uom.compare(self.qty_producing, len(lots)) != 0:
                raise UserError(_(
                    "The quantity to produce (%(qty)s) does not match the number of serial numbers selected (%(count)s).",
                    qty=uom.round(self.qty_producing), count=len(lots),
                ))
        elif production.product_tracking == 'lot' and len(lots) > 1:
            raise UserError(_(
                "The finished product %(product)s is tracked by lot: select a single lot number.",
                product=production.product_id.display_name,
            ))

    def _prepare_production(self, production):
        """Set the produced quantity and the lot/serial numbers on the order,
        exactly like the standard 'Produce' dialog does."""
        self.ensure_one()
        if self.lot_producing_ids:
            production.lot_producing_ids = [Command.set(self.lot_producing_ids.ids)]
        if production.product_tracking == 'serial':
            production.qty_producing = production.qty_produced + len(self.lot_producing_ids)
        else:
            production.qty_producing = production.qty_produced + self.qty_producing
        if production.product_tracking == 'lot' and not production.lot_producing_ids:
            production.action_generate_serial()
        production._set_qty_producing()

    def _check_consumption(self, production):
        issues = production._get_consumption_issues()
        if not issues:
            return
        details = "\n".join(
            "- %s: %s %s" % (product.display_name, production.product_uom_id.round(consumed), product.uom_name)
            for _order, product, consumed, _expected in issues
        )
        raise UserError(_(
            "The consumed quantities do not match the bill of materials of %(name)s:\n%(details)s\n"
            "Open the manufacturing order to adjust the consumed quantities, then record the production again.",
            name=production.name, details=details,
        ))

    def _create_scraps(self, production):
        self.ensure_one()
        scraps = self.env['stock.scrap']
        allowed_products = production.move_raw_ids.product_id | production.move_finished_ids.product_id
        for line in self.scrap_line_ids:
            if not line.product_id or line.product_uom_id.compare(line.scrap_qty, 0.0) <= 0:
                continue
            if line.product_id not in allowed_products:
                raise UserError(_(
                    "%(product)s is not a product of %(name)s: it cannot be scrapped from this order.",
                    product=line.product_id.display_name, name=production.name,
                ))
            is_finished = line.product_id == production.product_id
            values = {
                'product_id': line.product_id.id,
                'scrap_qty': line.scrap_qty,
                'product_uom_id': line.product_uom_id.id,
                'production_id': production.id,
                'origin': production.name,
                'company_id': production.company_id.id,
                'location_id': (production.location_dest_id if is_finished else production.location_src_id).id,
            }
            if line.lot_id:
                values['lot_id'] = line.lot_id.id
            reason_tag = self._get_scrap_reason_tag(line.reason)
            if reason_tag:
                values['scrap_reason_tag_ids'] = [Command.set(reason_tag.ids)]
            scraps |= self.env['stock.scrap'].create(values)
        action = False
        for scrap in scraps:
            result = scrap.action_validate()
            if isinstance(result, dict):
                action = result
        return scraps, action

    def action_confirm(self):
        self.ensure_one()
        production = self.mrp_production_id
        production._check_quick_production_state()
        self._check_quantities(production)

        group = production.production_group_id
        existing_productions = group.production_ids

        self._prepare_production(production)
        self._check_consumption(production)

        create_backorder = (
            self.create_backorder
            and production.product_uom_id.compare(self.remaining_after, 0.0) > 0
        )
        production.with_context(
            skip_backorder=True,
            mo_ids_to_backorder=[production.id] if create_backorder else [],
        ).button_mark_done()

        if production.state != 'done':
            raise UserError(_(
                "The production of %(name)s was not completed. Open the manufacturing order to finish it.",
                name=production.name,
            ))

        backorder = group.production_ids - existing_productions

        scraps, scrap_action = self._create_scraps(production)

        message = _(
            "%(name)s: %(qty)s %(uom)s produced.",
            name=production.name,
            qty=production.product_uom_id.round(self.qty_producing),
            uom=production.product_uom_id.name,
        )
        if create_backorder and backorder:
            message += " " + _(
                "Backorder %(names)s created for the remaining quantity.",
                names=", ".join(backorder.mapped('name')),
            )
        if scraps:
            message += " " + _("%(count)s scrap recorded.", count=len(scraps))
        if scrap_action:
            return scrap_action
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'title': _("Production Recorded"),
                'message': message,
                'next': {'type': 'ir.actions.act_window_close'},
                'sticky': False,
            },
        }


class MrpQuickProductionLine(models.TransientModel):
    _name = 'mrp.quick.production.line'
    _description = 'Quick Production Component'

    wizard_id = fields.Many2one('mrp.quick.production', required=True, ondelete='cascade')
    move_id = fields.Many2one('stock.move', string='Stock Move', readonly=True)
    product_id = fields.Many2one('product.product', string='Component', readonly=True)
    product_uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    demand_qty = fields.Float(string='Demand', digits='Product Unit', readonly=True)
    qty_to_consume = fields.Float(string='To Consume', digits='Product Unit', readonly=True)


class MrpQuickProductionScrap(models.TransientModel):
    _name = 'mrp.quick.production.scrap'
    _description = 'Quick Production Scrap Line'

    wizard_id = fields.Many2one('mrp.quick.production', required=True, ondelete='cascade')
    allowed_product_ids = fields.Many2many(
        'product.product', compute='_compute_allowed_product_ids')
    product_id = fields.Many2one(
        'product.product', string='Product', required=True,
        domain="[('id', 'in', allowed_product_ids)]")
    product_uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True,
        compute='_compute_product_uom_id', store=True, readonly=False, precompute=True)
    scrap_qty = fields.Float(string='Scrap Qty', digits='Product Unit', default=0.0)
    lot_id = fields.Many2one(
        'stock.lot', string='Lot/Serial',
        domain="[('product_id', '=', product_id)]")
    reason = fields.Char(string='Reason')

    @api.depends('wizard_id.mrp_production_id')
    def _compute_allowed_product_ids(self):
        for line in self:
            production = line.wizard_id.mrp_production_id
            line.allowed_product_ids = (
                production.move_raw_ids.product_id | production.move_finished_ids.product_id
                if production else False
            )

    @api.depends('product_id')
    def _compute_product_uom_id(self):
        for line in self:
            line.product_uom_id = line.product_id.uom_id or line.wizard_id.product_uom_id
