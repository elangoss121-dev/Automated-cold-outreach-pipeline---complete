#!/usr/bin/env python3
"""
Automated Cold Outreach Pipeline
Author: Antigravity Pair Programmer
Description: Discover similar companies, find decision-makers, and send personalized emails.
"""

import os
import sys
import time
import logging
import argparse
from dataclasses import dataclass
from typing import List, Tuple, Optional, Set
from functools import wraps
import requests
from dotenv import load_dotenv
from tabulate import tabulate

# Reconfigure stdout/stderr to UTF-8 to handle unicode symbols on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# -----------------------------------------------------------------------------
# LOGGING CONFIGURATION
# -----------------------------------------------------------------------------
# Ensure the logs directory exists
os.makedirs("logs", exist_ok=True)

# Create logger
logger = logging.getLogger("outreach_pipeline")
logger.setLevel(logging.INFO)
logger.propagate = False  # Prevent double logging to root logger

# File Handler
file_handler = logging.FileHandler("logs/outreach.log", encoding="utf-8")
file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logger.addHandler(file_handler)

# Console Handler
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(logging.Formatter("%(message)s"))
logger.addHandler(console_handler)

# -----------------------------------------------------------------------------
# DATA MODELS
# -----------------------------------------------------------------------------
@dataclass
class Contact:
    company_name: str
    company_domain: str
    industry: str
    contact_name: str
    job_title: str
    linkedin_url: str
    email: str


# -----------------------------------------------------------------------------
# RATE LIMITING & RETRY DECORATOR
# -----------------------------------------------------------------------------
def retry_api_calls(max_retries: int = 3):
    """
    Decorator that retries an API call up to max_retries times with exponential backoff.
    Retries on exceptions (such as network issues) or standard rate-limit status codes.
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            delay = 1
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except requests.exceptions.HTTPError as he:
                    status_code = he.response.status_code if he.response is not None else 500
                    # Retry on rate limits (429) or transient server errors (5xx)
                    if status_code == 429 or status_code >= 500:
                        logging.warning(
                            f"[Retry] Attempt {attempt}/{max_retries} failed for {func.__name__} "
                            f"(Status: {status_code}). Retrying in {delay}s..."
                        )
                        if attempt == max_retries:
                            raise he
                        time.sleep(delay)
                        delay *= 2
                    else:
                        # Don't retry on other client errors (400, 401, 403, 404)
                        raise he
                except Exception as e:
                    logging.warning(
                        f"[Retry] Attempt {attempt}/{max_retries} failed for {func.__name__} due to network/transient error: {e}. "
                        f"Retrying in {delay}s..."
                    )
                    if attempt == max_retries:
                        raise e
                    time.sleep(delay)
                    delay *= 2
        return wrapper
    return decorator


# -----------------------------------------------------------------------------
# API INTEGRATIONS
# -----------------------------------------------------------------------------
class OceanAPIClient:
    """Client for Ocean.io lookalike search services."""
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://api.ocean.io/v3/search/companies"

    @retry_api_calls(max_retries=3)
    def find_lookalikes(self, seed_domain: str, limit: int = 5) -> List[dict]:
        """Fetch similar companies based on a seed domain."""
        logger.info(f"API Request to Ocean.io (find_lookalikes) for seed: {seed_domain}")
        headers = {
            "X-Api-Token": self.api_key,
            "Content-Type": "application/json"
        }
        payload = {
            "size": limit,
            "fields": ["domain", "name", "industries"],
            "companiesFilters": {
                "lookalikeDomains": [seed_domain]
            }
        }
        
        response = requests.post(self.base_url, json=payload, headers=headers)
        logger.info(f"API Response from Ocean.io (find_lookalikes) status: {response.status_code}")
        response.raise_for_status()
        
        data = response.json()
        return data.get("companies", [])


class ProspeoAPIClient:
    """Client for Prospeo lead search and email enrichment services."""
    def __init__(self, api_key: str):
        self.api_key = api_key
        self.search_url = "https://api.prospeo.io/search-person"
        self.enrich_url = "https://api.prospeo.io/enrich-person"

    @retry_api_calls(max_retries=3)
    def search_contacts(self, domain: str) -> List[dict]:
        """Search contacts associated with a company domain."""
        logger.info(f"API Request to Prospeo (search_contacts) for domain: {domain}")
        headers = {
            "X-KEY": self.api_key,
            "Content-Type": "application/json"
        }
        payload = {
            "filters": {
                "company": {
                    "domains": [domain]
                }
            },
            "page": 1
        }
        
        response = requests.post(self.search_url, json=payload, headers=headers)
        logger.info(f"API Response from Prospeo (search_contacts) status: {response.status_code}")
        
        # Handle 400 NO_RESULTS gracefully instead of crashing
        if response.status_code == 400:
            res_json = response.json()
            if res_json.get("error_code") == "NO_RESULTS":
                logger.info(f"Prospeo returned NO_RESULTS for domain: {domain}")
                return []
                
        response.raise_for_status()
        return response.json().get("results", [])

    @retry_api_calls(max_retries=3)
    def enrich_contact(self, person_id: str) -> Optional[dict]:
        """Enrich a contact profile using person_id to retrieve verified email."""
        logger.info(f"API Request to Prospeo (enrich_contact) for ID: {person_id}")
        headers = {
            "X-KEY": self.api_key,
            "Content-Type": "application/json"
        }
        payload = {
            "data": {
                "person_id": person_id
            }
        }
        
        response = requests.post(self.enrich_url, json=payload, headers=headers)
        logger.info(f"API Response from Prospeo (enrich_contact) status: {response.status_code}")
        response.raise_for_status()
        
        res_json = response.json()
        if not res_json.get("error"):
            return res_json.get("response")
        return None


class BrevoAPIClient:
    """Client for sending transactional outreach emails via Brevo."""
    def __init__(self, api_key: str, sender_email: str, sender_name: str):
        self.api_key = api_key
        self.sender_email = sender_email
        self.sender_name = sender_name
        self.base_url = "https://api.brevo.com/v3/smtp/email"

    @retry_api_calls(max_retries=3)
    def send_email(self, recipient_email: str, recipient_name: str, subject: str, body: str) -> bool:
        """Send a personalized HTML transactional email to the recipient."""
        logger.info(f"API Request to Brevo (send_email) to: {recipient_email}")
        headers = {
            "accept": "application/json",
            "api-key": self.api_key,
            "content-type": "application/json"
        }
        
        # Convert plaintext newlines to HTML breaks for proper formatting
        html_body = body.replace("\n", "<br>")
        
        payload = {
            "sender": {"name": self.sender_name, "email": self.sender_email},
            "to": [{"email": recipient_email, "name": recipient_name}],
            "subject": subject,
            "htmlContent": f"<html><body>{html_body}</body></html>"
        }
        
        response = requests.post(self.base_url, json=payload, headers=headers)
        logger.info(f"API Response from Brevo (send_email) status: {response.status_code}")
        
        if response.status_code == 401:
            try:
                err_data = response.json()
                msg = err_data.get("message", "")
                if "unrecognised IP address" in msg:
                    logger.error(f"Brevo API 401 Unauthorized: {msg}")
                    print(f"\n[SECURITY ALERT] Brevo blocked dispatch: {msg}\n")
                    raise requests.exceptions.HTTPError(msg, response=response)
            except requests.exceptions.HTTPError as he:
                raise he
            except Exception:
                pass
        
        response.raise_for_status()
        return response.status_code in [200, 201, 202]


# -----------------------------------------------------------------------------
# HELPER FUNCTIONS
# -----------------------------------------------------------------------------
def get_first_name(full_name: str) -> str:
    """Extract first name from a full name string."""
    if not full_name:
        return "there"
    parts = full_name.strip().split()
    return parts[0] if parts else "there"


def generate_email_content(contact: Contact) -> Tuple[str, str]:
    """
    Generate the subject and body of the outreach email.
    Mentions first name, company name, industry, and is short & friendly.
    """
    first_name = get_first_name(contact.contact_name)
    subject = f"Quick question about {contact.company_name}"
    
    sender_name = os.getenv("BREVO_SENDER_NAME", "Elango")
    industry_str = contact.industry.lower() if contact.industry else "technology"
    
    body = (
        f"Hi {first_name},\n\n"
        f"I came across {contact.company_name} and noticed your work in the {industry_str} industry.\n\n"
        f"I was curious whether improving outbound lead generation is something your team is currently exploring.\n\n"
        f"Would you be open to a quick conversation?\n\n"
        f"Best,\n"
        f"{sender_name}"
    )
    return subject, body


def matches_title(job_title: str) -> bool:
    """Check if the job title matches any of the target decision-maker keywords."""
    if not job_title:
        return False
    target_titles = [
        "ceo", "founder", "co-founder", "president", "vp", "vice president",
        "head of growth", "head of sales", "cro", "coo", "cmo"
    ]
    title_lower = job_title.lower()
    return any(target in title_lower for target in target_titles)


# -----------------------------------------------------------------------------
# MAIN PIPELINE FLOW
# -----------------------------------------------------------------------------
def run_live_discovery(
    seed_domain: str,
    max_lookalikes: int,
    max_contacts: int,
    ocean_client: OceanAPIClient,
    prospeo_client: ProspeoAPIClient
) -> Tuple[List[Tuple[str, str, str]], List[Contact], int]:
    """Execute live Stage 1 and Stage 2 queries to discover companies and contacts."""
    # -------------------------------------------------------------------------
    # STAGE 1: Find Similar Companies
    # -------------------------------------------------------------------------
    print("\n[Stage 1/4] Finding lookalike companies...")
    logger.info(f"Starting Stage 1 lookup for lookalikes of: {seed_domain}")
    try:
        companies_raw = ocean_client.find_lookalikes(seed_domain, limit=max_lookalikes)
    except Exception as e:
        logger.error(f"Ocean.io API failed: {e}")
        print("API error when communicating with Ocean.io. Exiting.")
        sys.exit(1)

    if not companies_raw:
        logger.warning(f"No lookalike companies found for seed domain: {seed_domain}")
        print("No lookalike companies found. Exiting.")
        sys.exit(0)

    # Parse similar companies
    companies = []  # List of (name, domain, industry)
    for item in companies_raw:
        company_data = item.get("company", {})
        domain = company_data.get("domain")
        name = company_data.get("name")
        industries = company_data.get("industries", [])
        industry = industries[0] if industries else "Technology"
        if domain and name:
            companies.append((name, domain, industry))

    print(f"✓ Found {len(companies)} companies")
    logger.info(f"Stage 1 complete. Found companies: {[c[1] for c in companies]}")

    # -------------------------------------------------------------------------
    # STAGE 2: Find Decision Makers
    # -------------------------------------------------------------------------
    print("\n[Stage 2/4] Finding contacts...")
    logger.info("Starting Stage 2 decision-maker retrieval and enrichment")
    
    contacts: List[Contact] = []
    
    for c_name, c_domain, c_industry in companies:
        logger.info(f"Searching contacts for: {c_domain}")
        try:
            results = prospeo_client.search_contacts(c_domain)
        except Exception as e:
            logger.error(f"Prospeo search failed for domain {c_domain}: {e}")
            continue

        # Filter decision makers and enrich
        company_contacts_added = 0
        for item in results:
            if company_contacts_added >= max_contacts:
                break
                
            person = item.get("person", {})
            person_id = person.get("person_id")
            job_title = person.get("current_job_title") or ""
            
            if not person_id:
                continue
                
            if matches_title(job_title):
                # Enrich contact to retrieve email
                logger.info(f"Enriching contact: {person.get('full_name')} ({job_title})")
                
                # Free-tier rate limit delay
                time.sleep(2)
                
                try:
                    enriched = prospeo_client.enrich_contact(person_id)
                except Exception as e:
                    logger.error(f"Prospeo enrichment failed for ID {person_id}: {e}")
                    continue

                if enriched:
                    email_data = enriched.get("email", {})
                    email = email_data.get("email") if email_data else None
                    
                    if email:
                        contact_name = person.get("full_name") or f"{person.get('first_name', '')} {person.get('last_name', '')}".strip()
                        linkedin_url = person.get("linkedin_url") or ""
                        
                        contact_obj = Contact(
                            company_name=c_name,
                            company_domain=c_domain,
                            industry=c_industry,
                            contact_name=contact_name,
                            job_title=job_title,
                            linkedin_url=linkedin_url,
                            email=email
                        )
                        contacts.append(contact_obj)
                        company_contacts_added += 1
                        logger.info(f"Enriched decision maker added: {email}")

        if company_contacts_added == 0:
            logger.info(f"Skipped company {c_name} ({c_domain}): No decision maker contacts matching targets found.")

    # Deduplicate contacts based on email address
    unique_contacts: List[Contact] = []
    seen_emails: Set[str] = set()
    duplicates_removed = 0

    for c in contacts:
        email_lower = c.email.lower().strip()
        if email_lower in seen_emails:
            duplicates_removed += 1
            logger.info(f"Deduplicated duplicate email contact: {c.email}")
        else:
            seen_emails.add(email_lower)
            unique_contacts.append(c)

    print(f"✓ Found {len(unique_contacts)} contacts")
    logger.info(f"Stage 2 complete. Unique contacts count: {len(unique_contacts)}. Duplicates removed: {duplicates_removed}")

    return companies, unique_contacts, duplicates_removed


def run_pipeline(seed_domain: Optional[str] = None, mock: bool = False, mock_email: Optional[str] = None):
    """Run the entire automated cold outreach pipeline."""
    start_time = time.time()
    
    # Load Environment configuration
    load_dotenv()
    
    ocean_key = os.getenv("OCEAN_API_KEY")
    prospeo_key = os.getenv("PROSPEO_API_KEY")
    brevo_key = os.getenv("BREVO_API_KEY")
    sender_email = os.getenv("BREVO_SENDER_EMAIL")
    sender_name = os.getenv("BREVO_SENDER_NAME", "Elango")
    
    max_lookalikes = int(os.getenv("MAX_LOOKALIKE_COMPANIES", "5"))
    max_contacts = int(os.getenv("MAX_CONTACTS_PER_COMPANY", "3"))
    
    # Configuration Validation
    missing_vars = []
    if not mock:
        if not ocean_key: missing_vars.append("OCEAN_API_KEY")
        if not prospeo_key: missing_vars.append("PROSPEO_API_KEY")
        if not brevo_key: missing_vars.append("BREVO_API_KEY")
        if not sender_email: missing_vars.append("BREVO_SENDER_EMAIL")
    
    if missing_vars:
        logger.error(f"Missing environment variables in .env: {', '.join(missing_vars)}")
        sys.exit(1)

    # Initialize API Clients
    ocean_client = OceanAPIClient(ocean_key) if ocean_key else None
    prospeo_client = ProspeoAPIClient(prospeo_key) if prospeo_key else None
    brevo_client = BrevoAPIClient(brevo_key, sender_email, sender_name) if brevo_key and sender_email else None

    # Handle Mock Mode vs Live Discovery
    if mock:
        print("\n[Stage 1/4] Finding lookalike companies... (MOCK MODE)")
        logger.info("Running Stage 1 in mock mode.")
        time.sleep(1)
        companies = [
            ("Razorpay", "razorpay.com", "FinTech"),
            ("Cashfree Payments", "cashfree.com", "Payments"),
            ("Adyen", "adyen.com", "FinTech")
        ]
        print(f"✓ Found {len(companies)} companies")
        logger.info(f"Mock companies generated: {[c[1] for c in companies]}")

        print("\n[Stage 2/4] Finding contacts... (MOCK MODE)")
        logger.info("Running Stage 2 in mock mode.")
        time.sleep(1)
        
        target_email = mock_email if mock_email else (sender_email if sender_email else "test-recipient@example.com")
        unique_contacts = [
            Contact(
                company_name="Razorpay",
                company_domain="razorpay.com",
                industry="FinTech",
                contact_name="John Doe",
                job_title="Founder",
                linkedin_url="https://www.linkedin.com/in/johndoe",
                email=target_email
            ),
            Contact(
                company_name="Cashfree Payments",
                company_domain="cashfree.com",
                industry="Payments",
                contact_name="Jane Smith",
                job_title="CEO",
                linkedin_url="https://www.linkedin.com/in/janesmith",
                email="jane.smith@cashfree.com"
            )
        ]
        duplicates_removed = 1
        print(f"✓ Found {len(unique_contacts)} contacts")
        logger.info(f"Mock contacts generated. Duplicates removed: {duplicates_removed}")
    else:
        if not seed_domain:
            logger.error("A seed domain is required for live execution.")
            sys.exit(1)
        companies, unique_contacts, duplicates_removed = run_live_discovery(
            seed_domain, max_lookalikes, max_contacts, ocean_client, prospeo_client
        )

    if not unique_contacts:
        print("No contacts found after screening and deduplication. Exiting.")
        sys.exit(0)

    # -------------------------------------------------------------------------
    # STAGE 3: Safety Checkpoint
    # -------------------------------------------------------------------------
    print("\n[Stage 3/4] Review contacts")
    logger.info("Displaying safety checkpoint review table to user")
    
    table_data = []
    for c in unique_contacts:
        table_data.append([c.company_name, c.contact_name, c.job_title, c.email])
        
    print(tabulate(table_data, headers=["Company", "Contact", "Title", "Email"], tablefmt="grid"))
    
    # Prompt user for confirmation
    confirm = input("\nContinue sending emails? (Y/N): ").strip().lower()
    logger.info(f"User safety checkpoint response: {confirm}")
    
    if confirm not in ['y', 'yes']:
        logger.info("Pipeline terminated cleanly by user at Stage 3 checkpoint.")
        print("Outreach cancelled. Exiting cleanly.")
        sys.exit(0)

    # -------------------------------------------------------------------------
    # STAGE 4: Send Emails
    # -------------------------------------------------------------------------
    print("\n[Stage 4/4] Sending outreach emails...")
    logger.info("Dispatched outreach email sequence start")
    
    emails_sent = 0
    failed_sends = 0
    
    for c in unique_contacts:
        subject, body = generate_email_content(c)
        # Check if we should mock the email dispatch
        is_brevo_configured = (
            brevo_client is not None and 
            brevo_key and "xkeysib" in brevo_key and 
            sender_email and "@example.com" not in sender_email
        )
        
        if mock and not is_brevo_configured:
            print(f"✓ Sent to {c.email} (Mock Send)")
            logger.info(f"Mock email send to: {c.email}")
            emails_sent += 1
            time.sleep(0.2)
            continue

        try:
            success = brevo_client.send_email(
                recipient_email=c.email,
                recipient_name=c.contact_name,
                subject=subject,
                body=body
            )
            if success:
                print(f"✓ Sent to {c.email}")
                logger.info(f"Successful email outreach to: {c.email}")
                emails_sent += 1
            else:
                print(f"✗ Failed: {c.email}")
                logger.error(f"Email outreach failed to: {c.email}")
                failed_sends += 1
        except Exception as e:
            print(f"✗ Failed: {c.email}")
            logger.error(f"Email outreach failed with exception to: {c.email}. Error: {e}")
            failed_sends += 1

    # -------------------------------------------------------------------------
    # FINAL SUMMARY
    # -------------------------------------------------------------------------
    duration = round(time.time() - start_time, 2)
    summary = (
        "\n================================\n"
        "OUTREACH COMPLETED\n"
        "================================\n"
        f"Companies Found: {len(companies)}\n"
        f"Contacts Found: {len(unique_contacts)}\n"
        f"Emails Sent: {emails_sent}\n"
        f"Failed Sends: {failed_sends}\n"
        f"Duplicates Removed: {duplicates_removed}\n"
        f"Execution Time: {duration} seconds\n"
        "================================\n"
    )
    
    logger.info(f"Pipeline finished execution in {duration}s. Summarized statistics written to console.")
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Automated Cold Outreach Pipeline")
    parser.add_argument(
        "--domain", 
        type=str, 
        help="Seed company domain to find lookalikes (e.g. stripe.com)"
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run pipeline using mock data for verification"
    )
    parser.add_argument(
        "--mock-email",
        type=str,
        help="Target email address to send mock emails to (for verification)"
    )
    args = parser.parse_args()

    if args.mock:
        run_pipeline(mock=True, mock_email=args.mock_email)
    else:
        seed = args.domain
        if not seed:
            try:
                seed = input("Enter seed company domain (e.g. stripe.com): ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nExiting cleanly.")
                sys.exit(0)
                
        if not seed:
            print("A seed domain is required to run the pipeline. Exiting.")
            sys.exit(1)
            
        run_pipeline(seed_domain=seed)
