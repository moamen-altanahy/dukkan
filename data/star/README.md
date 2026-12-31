# Star export

Written by `scripts/export_star.py` out of the app's own database (`../dukkan-data2/shops/demo_tqxfbd_1ece86.db`). No row is typed by hand; an empty table is written with its header and says 0 rows.

| file | table | rows | columns |
| --- | --- | --- | --- |
| `entries` | entries | 17 | id, date, description |
| `entry_lines` | entry_lines | 37 | entry_id, account, debit, credit |
| `invoice_lines` | invoice_lines | 3 | invoice_id, sku, name, qty, unit_price, subtotal, vat, total |
| `invoices` | invoices | 3 | id, date, customer, subtotal, vat, total |
| `dim_products` | products | 10 | sku, name, price, cost, stock, tax_rate, name_ar |
| `return_lines` | return_lines | 0 | return_id, sku, qty |
| `returns` | returns | 0 | id, invoice_id, date, subtotal, vat, refund |
| `users` | users | 0 | username, salt, pw_hash, role, active |

Fact tables keep the grain of their source table: one row per record. Dimension tables are the tables marked `dim_`; join them on the id column they share with the fact table (`party_id`, `invoice_id`, `code`, ...).
