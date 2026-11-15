-- Deterministic seed: setseed + index arithmetic, so everyone gets the same
-- numbers and the eval suite can hard-code expected answers.
select setseed(0.4242);

insert into sales.regions (region_name, country) values
    ('North',     'United States'),
    ('South',     'United States'),
    ('West',      'United States'),
    ('UK & IE',   'United Kingdom'),
    ('DACH',      'Germany'),
    ('APAC',      'Singapore');

insert into sales.categories (category_name) values
    ('Networking'), ('Sensors'), ('Power'), ('Cabling'),
    ('Storage'), ('Compute'), ('Accessories'), ('Software');

insert into sales.products (sku, product_name, category_id, list_price, unit_cost, discontinued)
select 'SKU-' || lpad(g::text, 5, '0'),
       stem || ' ' || kind,
       1 + (g % 8),
       lp,
       round((lp * (0.40 + r * 0.22))::numeric, 2),
       r2 < 0.07
from (
    select g,
           (array['Atlas','Beacon','Cobalt','Delta','Ember','Forge','Granite','Harbor','Ion','Juniper','Kestrel','Lumen'])[1 + (g % 12)]
             || (array['','-X','-Pro','-Lite','-II','-Max','-S','-Plus','-Air','-One'])[1 + ((g / 12) % 10)] as stem,
           (array['Router','Switch','Gateway','Sensor','Hub','Relay','Adapter','Node'])[1 + ((g / 120) % 8)] as kind,
           round((19 + random() * 880)::numeric, 2) as lp,
           random() as r,
           random() as r2
    from generate_series(1, 120) g
) s;

insert into sales.customers (company_name, region_id, segment, signed_up_on, churned_on)
select stem || ' ' || kind,
       1 + (g % 6),
       (array['smb','smb','smb','mid_market','mid_market','enterprise'])[1 + (g % 6)],
       su,
       case when r < 0.08 then su + (90 + floor(random() * 600))::int end
from (
    select g,
           (array['North','Cascade','Vertex','Lumen','Pioneer','Summit','Orchard','Quartz','Meridian','Halcyon','Sable','Ridge'])[1 + (g % 12)]
             || (array['wind','gate','field','point','ridge','haven','bridge','crest','vale','mark'])[1 + ((g / 12) % 10)] as stem,
           (array['Logistics','Foods','Systems','Retail','Labs','Industries','Partners','Holdings'])[1 + ((g / 120) % 8)] as kind,
           date '2023-01-01' + (floor(random() * 1000))::int as su,
           random() as r
    from generate_series(1, 500) g
) s;

insert into sales.sales_reps (full_name, region_id, hired_on, is_active)
select first || ' ' || last,
       1 + (g % 6),
       date '2022-03-01' + (floor(random() * 1200))::int,
       (g % 7) <> 0
from (
    select g,
           (array['Ana','Ben','Chloe','Dev','Elena','Farid','Grace','Hugo','Iris','Jonas','Kiran','Lena'])[1 + (g % 12)] as first,
           (array['Alvarez','Brooks','Chen','Dubois','Eriksen','Freeman','Gupta','Haas'])[1 + ((g / 12) % 8)] as last
    from generate_series(1, 24) g
) s;

insert into sales.orders (customer_id, rep_id, placed_at, shipped_at, status, channel)
select customer_id,
       rep_id,
       ts,
       case when st in ('paid', 'refunded')
            then ts + make_interval(days => 1 + (g % 6), hours => (g % 11)) end,
       st,
       (array['web','web','web','partner','direct'])[1 + (g % 5)]
from (
    select g,
           1 + (g * 7919) % 500   as customer_id,
           1 + (g * 104729) % 24  as rep_id,
           timestamptz '2024-01-01 00:00:00+00' + make_interval(mins => (floor(random() * 1489000))::int) as ts,
           case when r < 0.80 then 'paid'
                when r < 0.90 then 'pending'
                when r < 0.96 then 'void'
                else 'refunded' end as st
    from (select g, random() as r from generate_series(1, 20000) g) x
) s;

insert into sales.order_items (order_id, line_no, product_id, quantity, unit_price, discount_pct)
select o.order_id,
       ln,
       p.product_id,
       1 + (o.order_id + ln) % 8,
       p.list_price,
       case when (o.order_id + ln) % 11 = 0 then 0.1000
            when (o.order_id + ln) % 23 = 0 then 0.2500
            else 0 end
from sales.orders o
cross join lateral generate_series(1, 1 + (o.order_id % 4)) ln
join sales.products p on p.product_id = 1 + (o.order_id * 31 + ln * 17) % 120;

insert into sales.payments (order_id, paid_at, gross_amount, fee_amount, net_amount, method)
select o.order_id,
       o.placed_at + make_interval(hours => 1 + (o.order_id % 48)),
       t.gross,
       round(t.gross * 0.029 + 0.30, 2),
       t.gross - round(t.gross * 0.029 + 0.30, 2),
       (array['card','card','ach','wire'])[1 + (o.order_id % 4)]
from sales.orders o
join (
    select order_id, round(sum(quantity * unit_price * (1 - discount_pct)), 2) as gross
    from sales.order_items
    group by order_id
) t using (order_id)
where o.status in ('paid', 'refunded');

insert into sales.refunds (order_id, refunded_at, amount, reason)
select p.order_id,
       p.paid_at + make_interval(days => 3 + (p.order_id % 20)),
       case when p.order_id % 3 = 0 then round(p.net_amount * 0.5, 2) else p.net_amount end,
       (array['damaged','wrong item','late delivery','duplicate charge'])[1 + (p.order_id % 4)]
from sales.payments p
join sales.orders o using (order_id)
where o.status = 'refunded';

analyze;
