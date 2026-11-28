import sqlite3
import html
from pathlib import Path
import re

import pandas as pd
import plotly.express as px
import streamlit as st

st.set_page_config(
    page_title="Job Market Analytics",
    page_icon="▦",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
        @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@600;700;800&display=swap');
        :root {
            --ink: #17243b;
            --muted: #748198;
            --blue: #3976d2;
            --line: #e6ebf2;
            --canvas: #f3f6fb;
        }
        .stApp { background: var(--canvas); color: var(--ink); }
        .block-container { max-width: 1500px; padding: 1.7rem 2.4rem 3rem; }
        h1, h2, h3, [data-testid="stMetricValue"] { font-family: 'Manrope', sans-serif; }
        p, label, input, button, [data-testid="stCaptionContainer"] { font-family: 'DM Sans', sans-serif; }
        [data-testid="stSidebar"] { background: #14233b; border-right: 1px solid #223653; }
        [data-testid="stSidebar"] > div:first-child { background: #14233b; }
        [data-testid="stSidebar"] * { color: #e7edf7; }
        [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p { color: #aab8cc; }
        [data-testid="stSidebar"] [data-testid="stFileUploader"] section {
            background: #1c2d48; border: 1px dashed #536985; border-radius: 9px;
        }
        [data-testid="stSidebar"] [data-testid="stFileUploader"] section * { color: #dce5f2; }
        [data-testid="stSidebar"] [data-testid="stMultiSelect"] [data-baseweb="tag"] {
            background: #304766; border: 0;
        }
        [data-testid="stSidebar"] [data-testid="stTextInput"] input {
            background: #1c2d48; border: 1px solid #3b506b; color: #f4f7fc;
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] > label { display: none; }
        [data-testid="stSidebar"] [role="radiogroup"] { gap: 5px; }
        [data-testid="stSidebar"] [role="radiogroup"] label {
            background: transparent; border-radius: 8px; padding: 8px 10px;
            color: #c4cfdf; transition: background .16s ease, color .16s ease;
        }
        [data-testid="stSidebar"] [role="radiogroup"] label:hover { background: #203652; color: #fff; }
        [data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {
            background: #2b4770; color: #fff; box-shadow: inset 3px 0 #77a8ff;
        }
        [data-testid="stSidebar"] [role="radiogroup"] label > div:first-child { display: none; }
        .brand { display: flex; align-items: center; gap: 11px; margin: 4px 0 25px; }
        .brand-mark {
            width: 36px; height: 36px; display: grid; place-items: center; border-radius: 10px;
            background: #3c78d8; color: white; font-size: 19px; font-weight: 700;
        }
        .brand-name { color: #fff; font: 800 15px 'Manrope', sans-serif; letter-spacing: 1.1px; }
        .brand-caption { color: #8fa2bd; font: 500 10px 'DM Sans', sans-serif; margin-top: 2px; }
        .nav-label { color: #8294ae; font: 700 10px 'DM Sans', sans-serif; letter-spacing: 1.2px; margin: 0 0 7px; }
        .page-heading { display: flex; align-items: flex-end; justify-content: space-between; gap: 20px; margin: 0 0 23px; }
        .eyebrow { color: #3976d2; font: 700 11px 'DM Sans', sans-serif; letter-spacing: 1.1px; text-transform: uppercase; margin-bottom: 5px; }
        .page-heading h1 { color: var(--ink); font-size: 29px; line-height: 1.2; margin: 0; }
        .page-subtitle { color: var(--muted); font: 400 13px 'DM Sans', sans-serif; margin-top: 7px; }
        .page-date { color: #61728b; font: 600 12px 'DM Sans', sans-serif; white-space: nowrap; padding: 9px 12px; background: #fff; border: 1px solid var(--line); border-radius: 8px; }
        .section-heading { color: var(--ink); font: 700 17px 'Manrope', sans-serif; margin: 25px 0 12px; }
        .section-note { color: var(--muted); font: 400 12px 'DM Sans', sans-serif; margin: -7px 0 14px; }
        .kpi-card {
            min-height: 126px; background: #fff; border: 1px solid #e8edf4; border-radius: 11px;
            padding: 16px 17px 14px; box-shadow: 0 4px 16px rgba(27, 46, 77, .045);
        }
        .kpi-top { display: flex; justify-content: space-between; align-items: center; }
        .kpi-label { color: #738198; font: 600 12px 'DM Sans', sans-serif; }
        .kpi-icon { width: 34px; height: 34px; display: grid; place-items: center; border-radius: 9px; font-size: 18px; }
        .kpi-icon.blue { background: #eaf2ff; color: #3976d2; }
        .kpi-icon.teal { background: #e5f6f3; color: #238b7b; }
        .kpi-icon.coral { background: #fff0e9; color: #d87850; }
        .kpi-icon.gold { background: #fff6df; color: #b3831d; }
        .kpi-value { color: var(--ink); font: 800 27px 'Manrope', sans-serif; line-height: 1.15; margin-top: 10px; }
        .kpi-foot { color: #8995a8; font: 400 11px 'DM Sans', sans-serif; margin-top: 5px; }
        .insight-card {
            min-height: 112px; background: #fff; border: 1px solid #e8edf4; border-radius: 10px;
            padding: 14px 16px; box-shadow: 0 4px 16px rgba(27, 46, 77, .04);
            border-top: 3px solid var(--accent);
        }
        .insight-label { color: #75839a; font: 600 11px 'DM Sans', sans-serif; text-transform: uppercase; letter-spacing: .45px; }
        .insight-value { overflow-wrap: anywhere; color: #1c2a42; font: 700 17px 'Manrope', sans-serif; margin: 8px 0 3px; }
        .insight-detail { color: #7d899d; font: 400 11px 'DM Sans', sans-serif; }
        .chart-heading { color: #24334c; font: 700 14px 'Manrope', sans-serif; margin: 5px 0 0; }
        .chart-caption { color: #8995a8; font: 400 11px 'DM Sans', sans-serif; margin: 3px 0 0; }
        .data-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
        [data-testid="stDataFrame"] { border: 1px solid #e5eaf1; border-radius: 9px; overflow: hidden; }
        [data-testid="stDownloadButton"] button { border-radius: 7px; border: 1px solid #d6e2f2; color: #2c5eaa; background: #fff; font-weight: 600; }
        [data-testid="stDownloadButton"] button:hover { border-color: #3976d2; color: #245cae; }
        [data-testid="stAlert"] { border-radius: 8px; }
        @media (max-width: 800px) {
            .block-container { padding: 1.2rem 1rem 2rem; }
            .page-heading { align-items: flex-start; flex-direction: column; }
            .page-heading h1 { font-size: 25px; }
            .page-date { white-space: normal; }
        }
    </style>
    """,
    unsafe_allow_html=True,
)

# --- Database loading ---
def load_database(db_bytes=None, db_path=None):
    if db_bytes is not None:
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            tmp.write(db_bytes)
            temp_path = tmp.name
        try:
            with sqlite3.connect(temp_path) as conn:
                tables = pd.read_sql_query(
                    "SELECT name FROM sqlite_master WHERE type='table'", conn
                )["name"].tolist()
                if "jobs" not in tables:
                    raise ValueError("The uploaded SQLite database does not contain a 'jobs' table.")
                return pd.read_sql_query('SELECT * FROM "jobs"', conn)
        finally:
            Path(temp_path).unlink(missing_ok=True)

    if db_path and Path(db_path).exists():
        with sqlite3.connect(str(db_path)) as conn:
            tables = pd.read_sql_query(
                "SELECT name FROM sqlite_master WHERE type='table'", conn
            )["name"].tolist()
            if "jobs" not in tables:
                raise ValueError("The database does not contain a 'jobs' table.")
            return pd.read_sql_query('SELECT * FROM "jobs"', conn)

    raise FileNotFoundError("Database file not found. Upload all_jobs_data.db using the sidebar.")

def clean_text(series):
    return series.fillna("").astype(str).str.strip()

def display_value(value):
    return value if value else "Not specified"

def experience_number(value):
    """Extract the first numeric experience value for grouping; unknown stays missing."""
    match = re.search(r"\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None

st.sidebar.markdown(
    '<div class="brand"><div class="brand-mark">J</div><div><div class="brand-name">JOB INSIGHTS</div><div class="brand-caption">MARKET INTELLIGENCE</div></div></div>',
    unsafe_allow_html=True,
)
st.sidebar.markdown('<div class="nav-label">WORKSPACE</div>', unsafe_allow_html=True)
page_labels = {
    "Overview": "▦   Overview",
    "Companies": "▤   Companies",
    "Locations": "⌖   Locations",
    "Experience": "◷   Experience",
    "Job Records": "≡   Job Records",
}
active_page = st.sidebar.radio(
    "Navigation",
    list(page_labels),
    format_func=page_labels.get,
    label_visibility="collapsed",
)
st.sidebar.markdown("<br>", unsafe_allow_html=True)
st.sidebar.markdown('<div class="nav-label">DATA SOURCE</div>', unsafe_allow_html=True)
uploaded_db = st.sidebar.file_uploader("Upload SQLite database (.db)", type=["db", "sqlite", "sqlite3"])

try:
    project_dir = Path(__file__).resolve().parent
    db_candidates = (
        project_dir / "all_jobs_data.db",
        project_dir / "output" / "all_jobs_data.db",
    )
    default_db = next((path for path in db_candidates if path.exists()), None)
    raw = load_database(uploaded_db.getvalue() if uploaded_db else None, default_db)
except Exception as exc:
    st.error(f"Unable to load database: {exc}")
    st.info("Keep all_jobs_data.db in the same folder as app.py, or upload it in the sidebar.")
    st.stop()

required_columns = [
    "Company", "Job_Title", "Job_ID", "Country", "City", "State",
    "Posting_Date", "Experience_Required", "Job_Description", "Job_URL", "Scraped_On"
]
missing_columns = [col for col in required_columns if col not in raw.columns]
if missing_columns:
    st.error("Missing required columns: " + ", ".join(missing_columns))
    st.stop()

df = raw.copy()
for col in required_columns:
    df[col] = clean_text(df[col])

# Date parsing is tolerant of blank or malformed values.
df["Posting_Date_Parsed"] = pd.to_datetime(df["Posting_Date"], errors="coerce")
df["Experience_Min"] = df["Experience_Required"].apply(experience_number)

# --- Sidebar filters ---
st.sidebar.markdown('<div class="nav-label">FILTER JOBS</div>', unsafe_allow_html=True)
title_search = st.sidebar.text_input("Search job title", placeholder="e.g. Python Developer")

filtered = df.copy()

if title_search.strip():
    filtered = filtered[
        filtered["Job_Title"].str.contains(title_search.strip(), case=False, na=False)
    ]

# --- Dashboard header and KPI row ---
total_jobs = len(filtered)
company_count = filtered.loc[filtered["Company"].ne(""), "Company"].nunique()
city_count = filtered.loc[filtered["City"].ne(""), "City"].nunique()
title_count = filtered.loc[filtered["Job_Title"].ne(""), "Job_Title"].nunique()

st.markdown(
    f'<div class="page-heading"><div><div class="eyebrow">JOB MARKET INTELLIGENCE</div><h1>{html.escape("Analytics Overview" if active_page == "Overview" else active_page)}</h1><div class="page-subtitle">A clear view of hiring demand, location patterns, and role requirements.</div></div><div class="page-date">{total_jobs:,} matching job records</div></div>',
    unsafe_allow_html=True,
)

if active_page == "Overview":
    kpi_items = [
        ("Total Jobs", total_jobs, "▣", "blue", "Matching records in this view"),
        ("Total Companies", company_count, "▤", "teal", "Distinct employers"),
        ("Total Cities", city_count, "⌖", "coral", "Cities represented"),
        ("Unique Job Titles", title_count, "≡", "gold", "Distinct roles listed"),
    ]
    kpi_columns = st.columns(4, gap="medium")
    for column, (label, value, icon, tone, footnote) in zip(kpi_columns, kpi_items):
        with column:
            st.markdown(
                f'<div class="kpi-card"><div class="kpi-top"><span class="kpi-label">{label}</span><span class="kpi-icon {tone}">{icon}</span></div><div class="kpi-value">{value:,}</div><div class="kpi-foot">{footnote}</div></div>',
                unsafe_allow_html=True,
            )

if filtered.empty:
    st.warning("No jobs match your search. Change or clear the job title search.")
    st.stop()

def style_chart(fig, height=330):
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=12, t=18, b=8),
        paper_bgcolor="rgba(255,255,255,0)",
        plot_bgcolor="rgba(255,255,255,0)",
        font=dict(family="DM Sans, sans-serif", color="#63728a", size=11),
        hoverlabel=dict(bgcolor="#17243b", font_color="#ffffff"),
        xaxis=dict(showgrid=True, gridcolor="#edf1f6", zeroline=False, title=None),
        yaxis=dict(showgrid=False, zeroline=False, title=None),
    )
    return fig


def render_bar_chart(data, field, heading, key, top_n=12):
    chart_data = data.copy()
    chart_data[field] = chart_data[field].replace("", "Not specified")
    counts = chart_data[field].value_counts().head(top_n).sort_values().reset_index()
    counts.columns = [field, "Jobs"]
    st.markdown(f'<div class="chart-heading">{heading}</div>', unsafe_allow_html=True)
    st.markdown('<div class="chart-caption">Job records by selected category</div>', unsafe_allow_html=True)
    fig = px.bar(
        counts,
        x="Jobs",
        y=field,
        orientation="h",
        text="Jobs",
        color_discrete_sequence=["#3976d2"],
    )
    fig.update_traces(marker_line_width=0, textposition="outside", cliponaxis=False, hovertemplate="%{y}<br>%{x:,} jobs<extra></extra>")
    fig.update_layout(showlegend=False, bargap=0.36)
    st.plotly_chart(style_chart(fig, max(260, 34 * len(counts) + 70)), width="stretch", config={"displayModeBar": False}, key=key)


def render_experience_chart(data, key):
    exp_data = data.loc[data["Experience_Required"].ne(""), "Experience_Required"]
    counts = exp_data.value_counts().head(10).reset_index()
    counts.columns = ["Experience", "Jobs"]
    st.markdown('<div class="chart-heading">Experience Requirements</div>', unsafe_allow_html=True)
    st.markdown('<div class="chart-caption">Most common stated requirements</div>', unsafe_allow_html=True)
    if counts.empty:
        st.info("No experience requirement values are available for the current filters.")
        return
    fig = px.pie(
        counts,
        names="Experience",
        values="Jobs",
        hole=0.66,
        color_discrete_sequence=["#3976d2", "#49a99b", "#f0b65a", "#e17d61", "#8e9dc0", "#62b9cf", "#7dba79", "#d887a8", "#8995a8", "#c2a15a"],
    )
    fig.update_traces(textinfo="percent", textposition="inside", insidetextfont=dict(color="white", size=10), hovertemplate="%{label}<br>%{value:,} jobs (%{percent})<extra></extra>")
    fig.update_layout(showlegend=True, legend=dict(orientation="v", x=1.02, y=0.5, font=dict(size=10)))
    st.plotly_chart(style_chart(fig, 340), width="stretch", config={"displayModeBar": False}, key=key)


def render_posting_trend(data, key):
    dated = data.loc[data["Posting_Date_Parsed"].notna()].copy()
    st.markdown('<div class="chart-heading">Job Posting Trends</div>', unsafe_allow_html=True)
    st.markdown('<div class="chart-caption">Daily posting volume from valid posting dates</div>', unsafe_allow_html=True)
    if dated.empty:
        st.info("Posting dates are blank or invalid for the selected records.")
        return
    daily = dated.groupby(dated["Posting_Date_Parsed"].dt.date).size().reset_index(name="Jobs")
    daily.columns = ["Posting Date", "Jobs"]
    daily = daily.sort_values("Posting Date")
    fig = px.line(daily, x="Posting Date", y="Jobs", markers=True)
    fig.update_traces(line=dict(color="#3976d2", width=2.5), marker=dict(color="#3976d2", size=6), hovertemplate="%{x}<br>%{y:,} jobs<extra></extra>")
    fig.update_layout(showlegend=False, xaxis=dict(showgrid=False, title=None), yaxis=dict(showgrid=True, gridcolor="#edf1f6", title=None))
    st.plotly_chart(style_chart(fig, 310), width="stretch", config={"displayModeBar": False}, key=key)


def render_insights(data):
    company_counts = data.loc[data["Company"].ne(""), "Company"].value_counts()
    city_counts = data.loc[data["City"].ne(""), "City"].value_counts()
    experience_counts = data.loc[data["Experience_Required"].ne(""), "Experience_Required"].value_counts()
    title_counts = data.loc[data["Job_Title"].ne(""), "Job_Title"].value_counts()
    state_counts = data.loc[data["State"].ne(""), "State"].value_counts()

    company = html.escape(company_counts.index[0]) if not company_counts.empty else "Not available"
    city = html.escape(city_counts.index[0]) if not city_counts.empty else "Not available"
    experience = html.escape(experience_counts.index[0]) if not experience_counts.empty else "Not specified"
    company_detail = f"{company_counts.iloc[0]:,} matching records" if not company_counts.empty else "No named companies in this view"
    city_detail = f"{city_counts.iloc[0]:,} matching records" if not city_counts.empty else "No named cities in this view"
    experience_detail = f"{experience_counts.iloc[0]:,} matching records" if not experience_counts.empty else "No stated experience values"
    insight_items = [
        ("Top hiring company", company, company_detail, "#3976d2"),
        ("Leading city", city, city_detail, "#2c9a88"),
        ("Most common experience", experience, experience_detail, "#e3a23b"),
    ]
    insight_columns = st.columns(3, gap="medium")
    for column, (label, value, detail, accent) in zip(insight_columns, insight_items):
        with column:
            st.markdown(
                f'<div class="insight-card" style="--accent:{accent}"><div class="insight-label">{label}</div><div class="insight-value">{value}</div><div class="insight-detail">{detail}</div></div>',
                unsafe_allow_html=True,
            )

    quality_notes = []
    if not state_counts.empty:
        quality_notes.append(f"Leading state: {html.escape(state_counts.index[0])}")
    if not title_counts.empty:
        quality_notes.append(f"Most repeated title: {html.escape(title_counts.index[0])}")
    missing_posting = int(data["Posting_Date_Parsed"].isna().sum())
    missing_experience = int(data["Experience_Required"].eq("").sum())
    missing_city = int(data["City"].eq("").sum())
    if missing_posting:
        quality_notes.append(f"{missing_posting:,} records have no valid posting date")
    if missing_experience:
        quality_notes.append(f"{missing_experience:,} records have no experience value")
    if missing_city:
        quality_notes.append(f"{missing_city:,} records have no city value")
    if quality_notes:
        st.caption("  ·  ".join(quality_notes))


def render_job_records(data, key_prefix):
    st.markdown('<div class="section-heading">Job Records</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="section-note">Showing {len(data):,} matching records. Select a job URL to open its listing.</div>', unsafe_allow_html=True)
    table = data[["Company", "Job_Title", "City", "State", "Posting_Date", "Job_URL"]].copy()
    table["Location"] = table.apply(
        lambda row: ", ".join(value for value in (row["City"], row["State"]) if value) or "Not specified",
        axis=1,
    )
    table = table[["Company", "Job_Title", "Location", "Posting_Date", "Job_URL"]]
    table.columns = ["Company", "Job Title", "Location", "Posting Date", "Job URL"]
    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        column_config={
            "Job URL": st.column_config.LinkColumn("Job URL", display_text="Open job"),
            "Job Title": st.column_config.TextColumn("Job Title", width="large"),
        },
        key=f"{key_prefix}-table",
    )
    csv = data[required_columns].to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "Download filtered jobs as CSV",
        data=csv,
        file_name="filtered_job_records.csv",
        mime="text/csv",
        key=f"{key_prefix}-download",
    )
    with st.expander("View all source fields"):
        st.dataframe(
            data[required_columns],
            width="stretch",
            hide_index=True,
            column_config={
                "Job_URL": st.column_config.LinkColumn("Job URL", display_text="Open job"),
                "Job_Description": st.column_config.TextColumn("Job Description", width="large"),
            },
            key=f"{key_prefix}-full-table",
        )


if active_page == "Overview":
    st.markdown('<div class="section-heading">Key Insights</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-note">Highlights calculated from the current filters</div>', unsafe_allow_html=True)
    render_insights(filtered)

    st.markdown('<div class="section-heading">Hiring Activity</div>', unsafe_allow_html=True)
    left, right = st.columns(2, gap="large")
    with left:
        render_bar_chart(filtered, "Company", "Jobs by Company", "overview-company")
    with right:
        render_bar_chart(filtered, "City", "Jobs by City", "overview-city")
    left, right = st.columns(2, gap="large")
    with left:
        render_bar_chart(filtered, "State", "Jobs by State", "overview-state")
    with right:
        render_experience_chart(filtered, "overview-experience")
    render_posting_trend(filtered, "overview-trend")
    render_job_records(filtered, "overview-records")
elif active_page == "Companies":
    st.markdown('<div class="section-heading">Company Hiring Activity</div>', unsafe_allow_html=True)
    render_bar_chart(filtered, "Company", "Jobs by Company", "companies-chart", top_n=20)
    render_job_records(filtered, "companies-records")
elif active_page == "Locations":
    st.markdown('<div class="section-heading">Location Distribution</div>', unsafe_allow_html=True)
    left, right = st.columns(2, gap="large")
    with left:
        render_bar_chart(filtered, "City", "Jobs by City", "locations-city", top_n=20)
    with right:
        render_bar_chart(filtered, "State", "Jobs by State", "locations-state", top_n=20)
    render_job_records(filtered, "locations-records")
elif active_page == "Experience":
    st.markdown('<div class="section-heading">Role Requirements</div>', unsafe_allow_html=True)
    left, right = st.columns([1, 1.5], gap="large")
    with left:
        render_experience_chart(filtered, "experience-chart")
    with right:
        render_posting_trend(filtered, "experience-trend")
    render_job_records(filtered, "experience-records")
else:
    render_job_records(filtered, "records-page")

st.caption("Data source: SQLite jobs table. All metrics and exports reflect the currently selected filters.")
