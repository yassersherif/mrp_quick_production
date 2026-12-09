# -*- coding: utf-8 -*-
{
    'name': 'Manufacturing Quick Production',
    'version': '19.0.1.0.0',
    'author': 'yasser sherif',
    'category': 'Manufacturing/Manufacturing',
    'summary': 'Record the produced quantity and the scrap of a manufacturing order from the orders list',
    'description': """
Manufacturing Quick Production
==============================

Adds a *Quick Production* button on each line of the Manufacturing Orders list.
It opens a small dialog that lets the user:

* record the produced quantity (full or partial, with an optional backorder),
* enter or pick the lot/serial numbers of the finished product,
* see which components will be consumed,
* record scrap with a reason, creating real scrap records linked to the MO.

The production is posted through the standard manufacturing order flow
(``qty_producing`` + ``button_mark_done``), so stock moves, work orders and
valuation behave exactly like a normal production.
    """,
    'depends': ['mrp'],
    'data': [
        'security/ir.model.access.csv',
        'wizard/mrp_quick_production_views.xml',
        'views/mrp_production_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
