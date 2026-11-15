-- Demo warehouse. Deliberately not clean: several plausible ways to compute
-- "revenue", two candidate date columns on orders, and statuses that have to be
-- excluded. That ambiguity is the thing the semantic layer is supposed to settle.

create extension if not exists vector;
create schema sales;

create table sales.regions (
    region_id   serial primary key,
    region_name text not null,
    country     text not null
);

create table sales.customers (
    customer_id   serial primary key,
    company_name  text not null,
    region_id     int  not null references sales.regions,
    segment       text not null,              -- smb | mid_market | enterprise
    signed_up_on  date not null,
    churned_on    date                        -- null = still a customer
);

create table sales.sales_reps (
    rep_id    serial primary key,
    full_name text not null,
    region_id int  not null references sales.regions,
    hired_on  date not null,
    is_active boolean not null default true
);

create table sales.categories (
    category_id   serial primary key,
    category_name text not null
);

create table sales.products (
    product_id   serial primary key,
    sku          text not null unique,
    product_name text not null,
    category_id  int  not null references sales.categories,
    list_price   numeric(10,2) not null,
    unit_cost    numeric(10,2) not null,
    discontinued boolean not null default false
);

create table sales.orders (
    order_id    serial primary key,
    customer_id int  not null references sales.customers,
    rep_id      int  references sales.sales_reps,
    placed_at   timestamptz not null,
    shipped_at  timestamptz,                  -- null while pending or void
    status      text not null,                -- paid | pending | void | refunded
    channel     text not null                 -- web | partner | direct
);

create table sales.order_items (
    order_id     int not null references sales.orders,
    line_no      int not null,
    product_id   int not null references sales.products,
    quantity     int not null,
    unit_price   numeric(10,2) not null,       -- price at time of order
    discount_pct numeric(5,4) not null default 0,
    primary key (order_id, line_no)
);

create table sales.payments (
    payment_id   serial primary key,
    order_id     int not null references sales.orders,
    paid_at      timestamptz not null,
    gross_amount numeric(12,2) not null,
    fee_amount   numeric(12,2) not null,       -- processor fee
    net_amount   numeric(12,2) not null,       -- gross - fee, what actually landed
    method       text not null
);

create table sales.refunds (
    refund_id   serial primary key,
    order_id    int not null references sales.orders,
    refunded_at timestamptz not null,
    amount      numeric(12,2) not null,        -- can be partial
    reason      text not null
);

create index on sales.orders (placed_at);
create index on sales.orders (status);
create index on sales.orders (customer_id);
create index on sales.order_items (product_id);
create index on sales.payments (order_id);
create index on sales.payments (paid_at);
create index on sales.refunds (order_id);
