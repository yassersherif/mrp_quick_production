# -*- coding: utf-8 -*-
from odoo import _, models
from odoo.exceptions import UserError

# States in which a manufacturing order can still be produced.
# 'to_close' is added to the requested confirmed/in-progress pair because a
# manufacturing order whose work orders are finished waits in that state
# before it is marked as done; it is the normal "mark as done" state of a
# work-order based order.
QUICK_PRODUCTION_STATES = ('confirmed', 'progress', 'to_close')


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    def _get_state_label(self):
        self.ensure_one()
        selection = dict(self._fields['state']._description_selection(self.env))
        return selection.get(self.state, self.state)

    def _check_quick_production_state(self):
        for production in self:
            if production.state not in QUICK_PRODUCTION_STATES:
                raise UserError(_(
                    "You cannot record production on %(name)s: it is in state \"%(state)s\".\n"
                    "Only confirmed, in progress or to close manufacturing orders can be produced.",
                    name=production.name,
                    state=production._get_state_label(),
                ))

    def _get_quick_production_component_values(self, qty_now):
        """Return the components that a production of ``qty_now`` units would
        consume, using the same formula as ``_set_qty_producing``."""
        self.ensure_one()
        values = []
        for move in self.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
            values.append({
                'move_id': move.id,
                'product_id': move.product_id.id,
                'product_uom_id': move.product_uom.id,
                'demand_qty': move.product_uom_qty,
                'qty_to_consume': move.product_uom.round(qty_now * move.unit_factor),
            })
        return values

    def _get_quick_scrap_line_values(self):
        """One scrap line per component of the order plus one for the finished
        product, so the user only has to type the scrapped quantities."""
        self.ensure_one()
        values = []
        seen = self.env['product.product']
        products = self.move_raw_ids.filtered(
            lambda m: m.state not in ('done', 'cancel')
        ).product_id
        for product in products:
            if product in seen:
                continue
            seen |= product
            values.append({
                'product_id': product.id,
                'product_uom_id': product.uom_id.id,
                'scrap_qty': 0.0,
            })
        if self.product_id not in seen:
            values.append({
                'product_id': self.product_id.id,
                'product_uom_id': self.product_uom_id.id,
                'scrap_qty': 0.0,
            })
        return values

    def action_open_quick_production(self):
        self.ensure_one()
        self._check_quick_production_state()
        return {
            'name': _("Quick Production - %(name)s", name=self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'mrp.quick.production',
            'view_mode': 'form',
            'views': [(self.env.ref('mrp_quick_production.mrp_quick_production_form_view').id, 'form')],
            'target': 'new',
            'context': {'default_mrp_production_id': self.id},
        }
