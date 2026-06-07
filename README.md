# Automated Cold Outreach Pipeline

A production-quality Python application that automates the discovery of similar companies (using **Ocean.io**), retrieves contact information for decision-makers (using **Prospeo**), conducts deduplication, and schedules highly personalized outreach emails (using **Brevo**).

This project demonstrates strong software engineering practices, PEP8 compliance, structured logging, rate-limit management, and robust error handling suitable for an SDE Intern assignment.

## Tech Stack

*   **Language:** Python 3.11+
*   **APIs:** Ocean.io v3 API, Prospeo API, Brevo API
*   **Key Libraries:** `requests`, `python-dotenv`, `tabulate`
*   **Architecture:** Modular, single-file codebase with structured stages.

---

## Project Structure

```text
project/
├── main.py            # Primary executable application script
├── .env               # Local configuration file (secrets)
├── .env.example       # Template for environment configuration
├── requirements.txt   # Declared application dependencies
├── README.md          # Implementation and setup documentation
└── logs/
    └── outreach.log   # Persisted execution traces and statistics
```

---

## Setup & Installation

### 1. Clone or Copy the Workspace
Ensure all project files are placed in your working directory.

### 2. Install Dependencies
Install the required packages using pip:
```bash
pip install -r requirements.txt
```

### 3. Environment Configuration
Copy `.env.example` to `.env` and fill in your credentials:
```bash
copy .env.example .env
```

Set the following keys in your `.env` file:
*   `OCEAN_API_KEY`: Your Ocean.io token.
*   `PROSPEO_API_KEY`: Your Prospeo API key.
*   `BREVO_API_KEY`: Your Brevo API key.
*   `BREVO_SENDER_EMAIL`: The email address verified in your Brevo dashboard.
*   `BREVO_SENDER_NAME`: The name you wish to appear as the email sender.

---

## Pipeline Execution

Run the script directly using Python:
```bash
python main.py
```

Alternatively, you can pass the seed domain directly via command-line arguments:
```bash
python main.py --domain stripe.com
```

---

## Functional Flow

```mermaid
graph TD
    A[Start: main.py] --> B[Load Environment & Setup Logging]
    B --> C[Stage 1: Find Lookalike Companies via Ocean.io]
    C -->|No Lookalikes| D[Exit Cleanly]
    C -->|Lookalikes Found| E[Stage 2: Find Contacts via Prospeo search-person]
    E --> G[Enrich Contacts via Prospeo enrich-person]
    G --> H[Deduplicate Emails & Count Duplicates]
    H --> I[Stage 3: Safety Checkpoint - Display tabulate Table]
    I -->|User enters 'N'| J[Exit Cleanly]
    I -->|User enters 'Y'| K[Stage 4: Personalize & Send Emails via Brevo]
    K --> L[Print Final Summary & Execution Time]
    L --> M[End]
```

### Stage 1 – Lookalike Company Discovery
Discovers similar companies based on a seed domain using Ocean.io. If no lookalikes are found, the pipeline terminates cleanly.

### Stage 2 – Decision-Maker Identification
Queries Prospeo to retrieve contacts for each similar company, filtering locally for target decision-maker titles:
`CEO, Founder, Co-Founder, President, VP, Vice President, Head of Growth, Head of Sales, CRO, COO, CMO`. Matches are enriched with verified emails.

### Stage 3 – Safety Checkpoint
Outputs all discovered leads in an interactive formatted table using the `tabulate` library. The user must explicitly type `Y` (Yes) to trigger Stage 4.

### Stage 4 – Outreach Dispatch
Personalizes outbound copy dynamically (e.g. customized greetings, company names, and industries) and dispatches them in HTML format using Brevo's transactional email endpoint.

---

## Technical Enhancements

*   **Rate-Limit Backoff:** Implements a custom `@retry_api_calls` decorator utilizing exponential backoff (1s, 2s, 4s) to handle API throttling (HTTP 429) and network failures gracefully.
*   **Throttling Prevention:** Incorporates a constant sleep delay (2 seconds) between successive Prospeo calls to conform to free-tier API rate limits.
*   **Structured Logging:** Persists structured logs inside `logs/outreach.log` including timestamp, log level, detailed API queries, responses, skipped companies, retries, and email metrics.
