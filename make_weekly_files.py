"""Simulate a company's weekly data exports by splitting the real Olist data by week.

Each event lands in the week it happened: orders by purchase date, deliveries by
arrival date, reviews by answer date. Writes inbox/<monday>/{orders,deliveries,reviews}.csv
"""
from pathlib import Path
import pandas as pd

HERE = Path(__file__).parent
SOURCE = HERE / "data"
FIRST, LAST = "2017-01-09", "2018-08-20"     # full weeks only; the data thins out after this


def monday(series):
    ts = pd.to_datetime(series)
    return (ts - pd.to_timedelta(ts.dt.weekday, unit="D")).dt.strftime("%Y-%m-%d")


def main():
    read = lambda n: pd.read_csv(SOURCE / f"olist_{n}_dataset.csv")
    orders, items = read("orders"), read("order_items")
    totals = items.groupby("order_id").agg(item_value=("price", "sum"), freight=("freight_value", "sum")).round(2)
    orders = orders.merge(read("customers")[["customer_id", "customer_state"]], on="customer_id")
    orders = orders.merge(totals, on="order_id", how="left")
    orders = orders.rename(columns={
        "order_purchase_timestamp": "purchased_at", "order_delivered_customer_date": "delivered_at",
        "order_estimated_delivery_date": "promised_at", "customer_state": "state"})
    reviews = read("order_reviews").rename(columns={"review_answer_timestamp": "answered_at"})
    feeds = {
        "orders": (orders[["order_id", "purchased_at", "state", "item_value", "freight"]], "purchased_at"),
        "deliveries": (orders.loc[orders.delivered_at.notna() & (orders.order_status == "delivered"),
                                  ["order_id", "purchased_at", "delivered_at", "promised_at"]], "delivered_at"),
        "reviews": (reviews[["review_id", "order_id", "review_score", "answered_at"]], "answered_at"),
    }
    weeks = set()
    for name, (df, when) in feeds.items():
        for week, part in df.groupby(monday(df[when])):
            if FIRST <= week <= LAST:
                folder = HERE / "inbox" / week
                folder.mkdir(parents=True, exist_ok=True)
                part.to_csv(folder / f"{name}.csv", index=False)
                weeks.add(week)
    print(f"Wrote {len(weeks)} weekly folders to inbox/")


if __name__ == "__main__":
    main()
