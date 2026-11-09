import multiprocessing
import os
import pathlib
import re
from utils.file_helpers import  read_json
import argparse
from multiprocessing import Pool, cpu_count, freeze_support
import random
import requests
from bs4 import BeautifulSoup

#####  input ####
current_path = pathlib.Path(__file__).parent.resolve()
user_agents_json  = read_json(F"{current_path}/utils/desktop_agents.json")

path = 'output_bannerbuz_20230308184958.txt'
keyword_list= ["password", "database", "email", "infect", "leak", "account","hush","key","credentials","account","hush","config"
               ,"bin","logs","service","ventor",'SQL',"exploit","site","website","hidden","hack"]

# keyword_list=["password","p4ssw0rd", "p@ssw0rd", "p@$$word", "p455w0rd",
#               "email","3m@il", "e-m@il", "em4il", "em@i1",
#               "credentials","cr3d3ntial$", "cred3ntialz", "cr3ds", "cr3d5",
#               "database","d@tab@s3", "d@t@b@se", "d8tabase", "d@t@b4s3",
#               "leak", "l3ak", "l34k", "l3@k", "l3@kz"]

PROXY = {
    'http': 'socks5h://localhost:9050',
    'https': 'socks5h://localhost:9050'
}

# These pages come from whatever the engines linked to, so they are fully
# untrusted: bound how long we read and how much we keep in memory.
REQUEST_TIMEOUT = (30, 60)  # (connect, read) seconds
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_PAGE_TEXT_CHARS = 100_000
MAX_CONTEXTS_PER_KEYWORD = 200
# Hard bound on the whole keyword-analysis stage.
ANALYSIS_TIMEOUT = int(os.environ.get("DARKWEB_ANALYSIS_TIMEOUT", "600"))
WHITESPACE_PATTERN = re.compile(r'\s+')

user_agents = user_agents_json.get("agents", [])

#####  Functions ####
def decode_body(body, declared_encoding):
    """Decode a page body, falling back to UTF-8 when the remote lies about its charset."""
    for encoding in (declared_encoding, 'utf-8'):
        if not encoding:
            continue
        try:
            return body.decode(encoding, errors='replace')
        except (LookupError, TypeError):
            continue
    return body.decode('utf-8', errors='replace')


# CLI Argument Parser
def parser_all():
    parser = argparse.ArgumentParser(description="Dark Web Keyword Searcher")
    parser.add_argument("--mp_units", type=int, default=0, help="Number of processing units (default: cores count - 1)")
    return parser.parse_args()

# ✅ Multiprocessing Function
def run(mp_units, func_args):
    """
    Runs multiprocessing to process search results.

    :param mp_units: Number of processing units.
    :param func_args: List of function arguments for multiprocessing.
    :return: List of all breaches found.
    """
    all_breaches = []
    print(f"🛠️ func_args being passed: {func_args}")

    # Determine the number of processing units
    units = mp_units if mp_units and mp_units > 0 else max((cpu_count() - 1), 1)

    print(f"search.py started with {units} processing units...")
    freeze_support()

    with Pool(units) as p:
        try:
            results_list = p.starmap_async(search_url, func_args).get(timeout=ANALYSIS_TIMEOUT)

            #  Merge results properly
            for res in results_list:
                if isinstance(res, list):  
                    all_breaches.extend(res)
                else:
                    print(f"Unexpected result type: {type(res)}, expected list. Skipping.")

        except multiprocessing.TimeoutError:
            print(f"❌ Keyword analysis timed out after {ANALYSIS_TIMEOUT} seconds.")
        except Exception as e:
            print(f"❌ Error in multiprocessing: {e}")
        finally:
            p.terminate()

    return all_breaches  #  Return final structured JSON

def search_url(result_entry, search, keyword_list):
    """
    Scrapes a website URL and dynamically searches for multiple keywords.
    
    :param result_entry: A dictionary from `self.results` containing {"engine": ..., "link": ...}.
    :param search: The keyword being searched.
    :param keyword_list: List of keywords to search for.
    :return: A list of dictionaries containing found keyword matches with surrounding context.
    """
    results = []
    print(f"🔍 Processing result_entry: {result_entry} (Type: {type(result_entry)})")
    
    if not isinstance(result_entry, dict):
        print(f"⚠️ Expected dictionary, but got {type(result_entry)}: {result_entry}")
        return []
    
    torurl = result_entry.get("link", "").strip()
    search_engine = result_entry.get("engine", "unknown")
    
    if not torurl.startswith("http://"):
        torurl = f"http://{torurl}"
    
    # Each process creates its own session
    session = requests.Session()
    session.proxies = {
        'http': 'socks5h://localhost:9050',
        'https': 'socks5h://localhost:9050'
    }
    
    retries = 1  # Retry mechanism
    for attempt in range(retries):
        headers = {}
        if user_agents:
            headers["User-Agent"] = random.choice(user_agents)
        try:
            response = session.get(torurl, timeout=REQUEST_TIMEOUT, headers=headers, stream=True)
            response.raise_for_status()

            # Read at most MAX_PAGE_BYTES: a hostile host can otherwise stream
            # until the container runs out of memory.
            body = b""
            for chunk in response.iter_content(chunk_size=65536):
                body += chunk
                if len(body) >= MAX_PAGE_BYTES:
                    print(f"⚠️ {torurl} exceeded {MAX_PAGE_BYTES} bytes, truncating.")
                    break
            response.close()
            html = decode_body(body, response.encoding)

            soup = BeautifulSoup(html, 'html.parser')
            
            # Remove all script and style elements and their contents
            # for script_or_style in soup(["script", "style"]):
            #     script_or_style.decompose()
            for element in soup([
                "script",        # JavaScript code
                "style",         # CSS styling
                "meta",          # Metadata
                "noscript",      # Fallback content for when JS is disabled
                "iframe",        # Embedded frames
                "object",        # Embedded objects like Flash
                "embed",         # Embedded content
                "head",          # Head section with metadata
                "header",        # Site headers often containing navigation
                "footer",        # Site footers with links/copyright
                "nav",           # Navigation menus
                "aside",         # Sidebars
                "form",          # Forms with inputs
                "button",        # Buttons
                "svg",           # Vector graphics
                "canvas",        # Drawing elements
                "link",          # External resource links
                "select",        # Dropdown menus
                "input",         # Form inputs
                "textarea",      # Text input areas
                "br",            # Line breaks that might add extra spaces
                "hr"             # Horizontal rules
            ]):
                element.decompose()
            # Get the text from the parsed HTML
            page_text = soup.get_text(separator=' ')
            
            # Clean up the text by normalizing whitespace
            page_text = WHITESPACE_PATTERN.sub(' ', page_text).strip()
            if len(page_text) > MAX_PAGE_TEXT_CHARS:
                page_text = page_text[:MAX_PAGE_TEXT_CHARS]
            
            # Create lowercase version for case-insensitive searching
            text_lower = page_text.lower()













            # page_text = response.text
            # text_lower = page_text.lower()
            
            
            print(f"✅ Successfully scraped {torurl} with User-Agent: {headers.get('User-Agent', 'default')}")
            break  # Exit loop if successful
        except requests.exceptions.RequestException as e:
            print(f"❌ Error scraping {torurl} (Attempt {attempt+1}/{retries}): {e}")
            continue  # Retry if failed
    else:
        print(f"🚨 Skipping {torurl} after {retries} failed attempts.")
        return []
    
    # Split the text into words for context extraction
    words = page_text.split()
    
    # Store full page text for this URL (will be added to all results from this URL)
    full_page_text = page_text
    
    # For each keyword, find all occurrences and extract surrounding context
    for keyword in keyword_list:
        if keyword.lower() in text_lower:
            keyword_lower = keyword.lower()
            count = text_lower.count(keyword_lower)
            
            # Get all character positions of the keyword
            positions = []
            pos = 0
            while True:
                pos = text_lower.find(keyword_lower, pos)
                if pos == -1:
                    break
                positions.append(pos)
                pos += len(keyword)
            
            # Extract context with 100 characters before and after each occurrence
            grouped_contexts = []
            context_chars = 100  # 100 characters before and after
            
            for char_pos in positions:
                # Calculate start and end positions for context
                start_pos = max(0, char_pos - context_chars)
                end_pos = min(len(page_text), char_pos + len(keyword) + context_chars)
                
                # Extract context
                context = page_text[start_pos:end_pos]
                
                # Add ellipsis if context is truncated
                if start_pos > 0:
                    context = "..." + context
                if end_pos < len(page_text):
                    context = context + "..."
                
                grouped_contexts.append(context)
                if len(grouped_contexts) >= MAX_CONTEXTS_PER_KEYWORD:
                    break
            
            results.append({
                "found_link": torurl,
                "word": keyword,
                "times": count,
                "contexts": grouped_contexts,  # List of merged contexts
                "full_page_text": full_page_text  # Full scraped text from the URL
            })
    
    return results
# ✅ Main Function to Run Search
def main(search, mp_units, results):
    """
    Main function to process search results and run keyword analysis.

    :param search: Search string.
    :param mp_units: Number of processing units.
    :param results: List of search results containing extracted links.
    :return: Processed breach results in JSON format.
    """
    print("🚀 Starting keyword analysis...")

    if not results:
        print("\nNo results exist.")
        return []

    print(f"🔎 Processing {len(results)} links...")
    # Add search term to keyword list, stripping quotes if present (for exact match).
    # Build a per-request copy: appending to the module level list would leak
    # earlier searches into every later one and grow without bound.
    search_term_clean = search.lower().strip('"').strip("'")
    request_keywords = list(keyword_list)
    if search_term_clean and search_term_clean not in request_keywords:
        request_keywords.append(search_term_clean)

    # Remove `session` from func_args (it’s created per process now)
    func_args = [(entry, search, request_keywords) for entry in results]

    if func_args:
        extracted_data = run(mp_units, func_args)

        # ✅ Reorder each entry to have "searched_term" first
        extracted_data = [
            {"searched_term": search, **entry} for entry in extracted_data
        ]

        # Add the search term to the results if it's not already present
        search_term_lower = search.lower().strip('"')
        search_term_found = any(
            entry.get("word", "").lower() == search_term_lower 
            for entry in extracted_data
        )
        
        if not search_term_found and extracted_data:
            # Get the first found link to associate with the search term
            first_link = extracted_data[0].get("found_link", "")
            extracted_data.insert(0, {
                "searched_term": search,
                "found_link": first_link,
                "word": search_term_lower,
                "times": 0,
                "contexts": []
            })

        return extracted_data
    else:
        print("\n⚠️ No valid URLs to process.")
        return []
