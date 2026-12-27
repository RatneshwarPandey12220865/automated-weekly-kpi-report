# Automated weekly KPI report

**Problem.** Weekly reports made by hand are slow, and bad data slips through unnoticed.

**Answer.** One command loads the new files, cleans them, checks them, calculates 7 KPIs and writes a report that says what is unusual. I replayed 85 weeks of real Olist data through it. It flagged the 2018 delivery crisis in the **week of 12 March**, when late deliveries were 12.3%, three weeks before the 20.3% peak.

Open [the crisis-week report](reports/report_2018-04-02.html) for the best example.

## How it works
```
inbox/<week>/*.csv  ->  clean  ->  check  ->  SQLite  ->  kpis.sql  ->  HTML report + Excel history
                                     |
                                     +-> bad week: nothing loaded, reason logged, exit code 1
```

| Step | What it does |
|---|---|
| Clean | Removes duplicates; rejects rows with bad dates, missing or non-positive order values, impossible delivery dates, or scores outside 1-5 |
| Check | Refuses the whole week if a file or column is missing, or if more than 5% of a file is unusable |
| Load | A week loads completely or not at all. Running twice never double-counts. A fixed week is picked up on the next run |
| Alert | Flags a KPI more than 2 standard deviations from its previous 8 weeks |

**KPIs:** orders, revenue, average order value, late deliveries, delivery days, average review, 1-2 star reviews.

## Run it
Download the CSV files from [Kaggle](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) into `data/`, then:
```
pip install -r requirements.txt
python make_weekly_files.py                  # simulates weekly exports
python kpi_pipeline.py                       # loads new weeks, reports on the latest
python kpi_pipeline.py --week 2018-04-02     # reports on a chosen week
python -m unittest                           # 6 tests
```
To automate it, point Windows Task Scheduler at `run_weekly.bat`, for example every Monday at 08:00.

## Limits
- The weekly files are real data split by week, not a live company feed.
- The last week (20 August 2018) shows a revenue drop. The public dataset thins out there, so do not read it as a business problem.
- With 7 KPIs checked every week, some alerts will be random. An alert means "look here", not "something is broken".
- An 8-week average does not know about seasons such as Black Friday.

## Data source
[Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce), published by Olist on Kaggle. The raw files are not stored in this repository.
