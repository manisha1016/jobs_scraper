# Job Market Analytics

This project collects job listings from Infosys, HCLTech, IBM, Wipro, and Zoho, stores them in SQLite, and provides an interactive Streamlit dashboard.

## Project files

- `jobs_scraper.py` - scrapes configured company career sites and updates the generated data files.
- `app.py` - Streamlit dashboard for filtering, visualizing, and exporting job records.
- `config.json` - role, date-range, page-count, and company settings.
- `output/all_jobs_data.db` - append-only SQLite source of truth.
- `output/all_jobs_data.csv` - full database snapshot in CSV format.
- `output/all_jobs_data.xlsx` - full database snapshot in Excel format.

## Setup

Use Python 3.9 or newer.

```powershell
cd Project
py -m pip install -r requirements.txt
python -m playwright install chromium
```

## Configuration

Edit `config.json` before running the scraper:

- `roles`: job titles or keywords sent to each company's search.
- `last_n_days`: maximum posting age to collect.
- `pages_per_7_days`: pagination depth used for supported company sites.
- `companies`: enable or disable each company and choose visible or headless browser mode.

An enabled company can be shown with `headless: true`; set it to `false` to watch the browser while scraping.

## Run the scraper

```powershell
python jobs_scraper.py
```

The scraper initializes the SQLite database, imports an existing CSV if present, skips duplicate job URLs, and rebuilds both export files after all enabled companies finish.

## Start the dashboard

```powershell
streamlit run app.py
```

The dashboard loads `output/all_jobs_data.db` automatically. You can also upload a SQLite database from the sidebar.

## Generated data notes

- HCLTech and Zoho listings may not expose a posting date, so their `Posting_Date` can be blank. Use `Scraped_On` for the collection date.
- Existing jobs are never deleted or overwritten.
- Do not edit the database, CSV, or Excel files while a scraping run or Excel process is using them.