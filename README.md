# Job Market Analytics

Job Market Analytics is an end-to-end Python project that scrapes active job listings from **Infosys, HCLTech, IBM, Wipro, and Zoho**, stores them in SQLite, and presents the collected data through an interactive Streamlit dashboard.

The project is designed for recruiters and candidates who want to:

- Monitor hiring activity across major Indian employers.
- Compare demand by company, city, state, and experience level.
- Search and filter job records by title or location.
- Export filtered jobs to CSV.
- Review the latest jobs directly through their original listing URLs.

## Dashboard Preview

![Job Market Analytics dashboard](dashboard.png)

The dashboard includes overview metrics, key hiring insights, company and location charts, experience analysis, posting trends, navigation pages, sidebar filters, and searchable job records.

## Features

### Data collection

- Scrapes five configured company career sites.
- Supports role-based search through `config.json`.
- Filters jobs by the configured posting age.
- Uses a separate Playwright browser for each enabled company.
- Supports visible and headless browser modes.
- Captures company, title, job ID, country, city, state, posting date, experience, description, URL, and scrape date.

### Data storage

- Uses SQLite as the append-only source of truth.
- Adds a unique index on `Job_URL`.
- Skips duplicate listings by canonicalized URL.
- Imports existing rows from the CSV on startup.
- Never deletes or overwrites existing database records.

### Dashboard

- Overview of jobs, companies, cities, and unique titles.
- Top hiring company, leading city, state, and common experience requirements.
- Company, city, state, experience, and posting-date visualizations.
- Title, company, location, state, and experience filters.
- Upload support for custom SQLite databases.
- Filtered CSV download.
- Direct links to original job listings.

## Project structure

```text
Project/
|-- app.py                       # Streamlit dashboard
|-- jobs_scraper.py              # Playwright scraper and data pipeline
|-- config.json                  # Roles, date range, pagination, and companies
|-- requirements.txt             # Python dependencies
|-- dashboard.png                # Dashboard screenshot
|-- output/
|   |-- all_jobs_data.db         # SQLite source of truth
|   |-- all_jobs_data.csv        # Full CSV snapshot
|   |-- all_jobs_data.xlsx       # Full Excel snapshot
|   `-- README.md                # Output-folder documentation
`-- README.md                    # Project documentation
```

## Technology stack

| Component | Technology |
|---|---|
| Web scraping | Python, Playwright |
| Data processing | Pandas |
| Database | SQLite |
| Dashboard | Streamlit |
| Charts | Plotly Express |
| CSV export | Pandas |
| Excel export | Pandas, openpyxl |

## Workflow

```mermaid
flowchart LR
    A[Edit config.json] --> B[Run jobs_scraper.py]
    B --> C{Enabled companies}
    C --> D[Infosys]
    C --> E[HCLTech]
    C --> F[IBM]
    C --> G[Wipro]
    C --> H[Zoho]
    D --> I[Normalize job records]
    E --> I
    F --> I
    G --> I
    H --> I
    I --> J[Insert unique URLs into SQLite]
    J --> K[Export CSV and Excel snapshots]
    K --> L[Streamlit dashboard]
    L --> M[Filters and charts]
    L --> N[Job table and CSV download]
```

### Step-by-step process

1. The scraper reads `config.json`.
2. It creates `output/` and initializes `output/all_jobs_data.db`.
3. It optionally imports job rows from an existing CSV.
4. It launches Playwright for every enabled company.
5. Each scraper searches for the configured roles and extracts job details.
6. URLs are normalized and checked against existing database URLs.
7. Only new records are inserted into SQLite.
8. A complete database snapshot is exported to CSV and Excel.
9. The Streamlit app loads the database and builds the dashboard.
10. Sidebar filters update every chart and the displayed job table.

## Installation

Python 3.9 or newer is recommended. Run the commands from the project directory:

```powershell
cd "C:\Users\manis\OneDrive\Pictures\Desktop\Infotech\Project"
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
python -m playwright install chromium
```

If `py` is unavailable, replace it with `python` in the installation command.

## Configuration

Example `config.json`:

```json
{
  "roles": ["Software Engineer"],
  "last_n_days": 3,
  "pages_per_7_days": 10,
  "companies": {
    "infosys": { "enabled": true, "headless": false },
    "hcl": { "enabled": true, "headless": false },
    "ibm": { "enabled": true, "headless": true },
    "wipro": { "enabled": true, "headless": true },
    "zoho": { "enabled": true, "headless": true }
  }
}
```

| Setting | Description |
|---|---|
| `roles` | Job title or list of titles sent to company searches. |
| `last_n_days` | Maximum number of recent days to collect. |
| `pages_per_7_days` | Controls pagination depth for supported listings. |
| `enabled` | Set to `false` to skip a company. |
| `headless` | Set to `true` to run the browser without a visible window. |

An empty role list may allow broader or all-role collection on company sites that support it.

## Running the scraper

```powershell
python jobs_scraper.py
```

At the end of each run, the console reports:

- Total jobs in the database.
- New jobs added by the run.
- Jobs scraped by each company.
- Any company-level failures.
- Generated CSV and database locations.
- Excel export status.

Close Excel before rerunning the scraper if the `.xlsx` file is open. A locked export may prevent Excel output from being refreshed.

## Running the dashboard

```powershell
streamlit run app.py
```

Open the local URL printed by Streamlit, normally:

```text
http://localhost:8501
```

The dashboard loads `output/all_jobs_data.db` automatically. To analyze another dataset, upload a SQLite database containing a `jobs` table through the sidebar.

## Generated data

| File | Purpose |
|---|---|
| `output/all_jobs_data.db` | Authoritative append-only SQLite database. |
| `output/all_jobs_data.csv` | Full database snapshot rebuilt after scraping. |
| `output/all_jobs_data.xlsx` | Excel-friendly snapshot with filters and sized columns. |

Each database row has this 11-column schema:

```text
Company
Job_Title
Job_ID
Country
City
State
Posting_Date
Experience_Required
Job_Description
Job_URL
Scraped_On
```

## Data notes

- HCLTech and Zoho may not expose posting dates, so their `Posting_Date` values can be blank.
- Use `Scraped_On` for the date a HCLTech or Zoho listing was collected.
- Duplicate job URLs are ignored.
- Existing database records are not deleted or overwritten.
- A temporary Infosys diagnostics directory may be created during troubleshooting and is excluded by `.gitignore`.
- Missing text values are stored as empty strings rather than `NA`.

## Troubleshooting

### Streamlit cannot find the database

Ensure `output/all_jobs_data.db` exists, or upload a compatible `.db`, `.sqlite`, or `.sqlite3` file from the sidebar.

### Playwright browser is missing

Run:

```powershell
python -m playwright install chromium
```

### A company scraper fails

One company failure does not stop the others. Check the console message for the company, refresh network access, and rerun the scraper.

### Excel file is locked

Close `output/all_jobs_data.xlsx` in Excel and rerun `jobs_scraper.py`.

### No jobs are added

The scraper de-duplicates by URL, so rerunning shortly after a successful run may correctly show zero new records.

## Maintenance

Before committing changes:

1. Activate or select the intended Python environment.
2. Run `python -m compileall app.py jobs_scraper.py`.
3. Start the dashboard and verify it loads.
4. Run a limited scraping configuration if career-site behavior has changed.
5. Confirm SQLite, CSV, and Excel exports are readable.

## License

No license has been specified for this project. Add a license file before distributing or publishing the project externally.
