# ======================= backend.py =======================
import os
import re
import json
import ctypes
import requests
import traceback
import fitz  # PyMuPDF
import glob
from concurrent.futures import ThreadPoolExecutor, as_completed
# from flask import Flask, request, jsonify
from flask import Flask, request, jsonify, render_template

from flask_cors import CORS

# ==========================================================
# Flask + Config
# ==========================================================
app = Flask(__name__)
CORS(app)  # Allow all origins (frontend access)

# @app.route('/')
# def home():
#     return "✅ Flask backend is running successfully!"

@app.route('/')
def home():
    return render_template("index.html")


# ----- Configuration -----
CORE_API_KEY = os.environ.get("CORE_API_KEY")
if not CORE_API_KEY:
    # Local testing key (may be expired). Replace with your valid key in env for production.
    CORE_API_KEY = "Qxa0qAV28M45hSmZfX1TboCkyGdNBLu3"

CORE_BASE = "https://api.core.ac.uk/v3/search/works"
MAX_CORE_RESULTS = 12
WORKERS = 6
K_DEFAULT = 3
PORT = int(os.environ.get("PORT", 5000))

LOCAL_CORPUS_DIR = "local_corpus"
os.makedirs(LOCAL_CORPUS_DIR, exist_ok=True)

CACHE_DIR = "core_cache"
os.makedirs(CACHE_DIR, exist_ok=True)

# ==========================================================
# Utility Functions
# ==========================================================
def clean_text(text):
    """Lowercase, remove punctuation and normalize spaces."""
    if text is None:
        return ""
    text = text.lower()
    text = re.sub(r"[^a-z0-9'\s]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def safe_filename(s):
    """Generate a filesystem-safe filename."""
    if not s:
        return "file"
    return re.sub(r"[^0-9A-Za-z._-]", "_", s)[:180]


# ==========================================================
# Load C Shared Library (compute_similarity)
# ==========================================================
LIB_PATH_SO = "./libplagiarism.so"
LIB_PATH_DLL = "./plagiarism.dll"

if os.path.exists(LIB_PATH_SO):
    lib = ctypes.CDLL(LIB_PATH_SO)
elif os.path.exists(LIB_PATH_DLL):
    lib = ctypes.CDLL(LIB_PATH_DLL)
else:
    raise FileNotFoundError("Compiled library (libplagiarism.so or plagiarism.dll) not found. Please compile your C file first.")

lib.compute_similarity.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
lib.compute_similarity.restype = ctypes.c_double


def compute_similarity_c(target_text, ref_text, k):
    """Call the C library function to compute similarity between two texts."""
    try:
        t_bytes = target_text.encode("utf-8", errors="ignore")
        r_bytes = ref_text.encode("utf-8", errors="ignore")
        sim = lib.compute_similarity(ctypes.c_char_p(t_bytes), ctypes.c_char_p(r_bytes), ctypes.c_int(k))
        return float(sim)
    except Exception as e:
        print("[C CALL ERROR]", e)
        traceback.print_exc()
        return 0.0


# ==========================================================
# CORE API Integration (robust parsing)
# ==========================================================
def parse_core_items(json_obj):
    """Normalize CORE response items to a list of dicts with title, abstract, downloadUrl(s)."""
    items = []
    # CORE sometimes uses 'data' or 'results'
    raw_list = json_obj.get("data") or json_obj.get("results") or []
    for item in raw_list:
        # try multiple places for title and abstract
        title = item.get("title") or (item.get("metadata") or {}).get("title") or item.get("displayName") or ""
        abstract = item.get("description") or item.get("abstract") or (item.get("metadata") or {}).get("description") or ""
        # downloadUrl variants
        downloadUrl = item.get("downloadUrl") or (item.get("metadata") or {}).get("downloadUrl")
        # sourceFulltextUrls is often a list
        source_urls = item.get("sourceFulltextUrls") or item.get("sourceUrls") or []
        # links sometimes contain typed entries like "@{type=download; url=...}"
        links = item.get("links") or []
        # normalize urls list
        urls = []
        if isinstance(downloadUrl, str) and downloadUrl.strip():
            urls.append(downloadUrl)
        elif isinstance(downloadUrl, list):
            urls.extend(downloadUrl)
        if isinstance(source_urls, list):
            urls.extend([u for u in source_urls if isinstance(u, str) and u.strip()])
        # handle 'links' entries that may be dict-like or strings
        for l in links:
            # If CORE returned structured links as dicts (python clients), handle that
            if isinstance(l, dict):
                typ = l.get("type")
                url = l.get("url")
                if url:
                    urls.append(url)
            else:
                # some clients produce string-like representations; try to extract url
                try:
                    s = str(l)
                    # crude url extraction
                    found = re.findall(r"https?://[^\]\s\}]+", s)
                    if found:
                        urls.extend(found)
                except:
                    pass

        # remove duplicates & empty
        urls = list(dict.fromkeys([u for u in urls if u and isinstance(u, str)]))

        items.append({
            "title": title.strip(),
            "abstract": abstract.strip(),
            "urls": urls
        })
    return items


def core_search(query, page_size=MAX_CORE_RESULTS):
    """Search CORE, try a few header formats, return normalized items list."""
    if not CORE_API_KEY:
        print("[CORE] Warning: API key not set. Returning no results.")
        return []

    headers_attempts = [
        {"Authorization": CORE_API_KEY},
        {"Authorization": f"Bearer {CORE_API_KEY}"},
        {"X-API-Key": CORE_API_KEY}
    ]
    params = {"q": query, "page": 1, "pageSize": page_size}
    last_exc = None

    for headers in headers_attempts:
        try:
            print(f"[CORE] Searching with headers={list(headers.keys())}  query='{query[:200]}'")
            r = requests.get(CORE_BASE, headers=headers, params=params, timeout=15)
            print(f"[CORE] status={r.status_code}")
            snippet = (r.text[:1000] + "...") if len(r.text) > 1000 else r.text
            print(f"[CORE] response snippet: {snippet[:800]}")
            r.raise_for_status()
            data = r.json()
            items = parse_core_items(data)
            print(f"[CORE] parsed {len(items)} items")
            return items
        except Exception as e:
            print("[CORE] attempt failed with headers", headers, "error:", e)
            last_exc = e
    print("[CORE] All header attempts failed; last error:", last_exc)
    return []


def fetch_and_extract_text(url):
    """Download and extract text (PDF or HTML)."""
    try:
        headers = {"User-Agent": "AcademicPlagiarismChecker/1.0 (+contact@example.com)"}
        r = requests.get(url, headers=headers, timeout=25)
        r.raise_for_status()
        content_type = r.headers.get("Content-Type", "").lower()
        # PDF detection
        if "pdf" in content_type or url.lower().endswith(".pdf"):
            pdf_bytes = r.content
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            text_pages = [p.get_text() for p in doc]
            return "\n".join(text_pages)
        # fallback: plain html/text
        text = r.text
        text = re.sub(r"<script.*?>.*?</script>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<style.*?>.*?</style>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        return text
    except Exception as e:
        print("[FETCH ERROR]", url, e)
        return ""


# ==========================================================
# Local corpus fallback helpers
# ==========================================================
def load_text_from_file(path):
    """Read PDF or text file and return raw text (best-effort)."""
    try:
        if path.lower().endswith(".pdf"):
            with open(path, "rb") as fh:
                doc = fitz.open(stream=fh.read(), filetype="pdf")
                return "\n".join([p.get_text() for p in doc])
        else:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                return fh.read()
    except Exception as e:
        print("[LOCAL READ ERROR]", path, e)
        return ""


def compare_with_local_corpus(target_text, k, top_n=1):
    """Compare target with every file in local_corpus, return top_n results."""
    files = glob.glob(os.path.join(LOCAL_CORPUS_DIR, "*"))
    results = []
    for fpath in files:
        txt = load_text_from_file(fpath)
        if not txt or len(txt.strip()) < 20:
            continue
        txt_clean = clean_text(txt)
        try:
            sim = compute_similarity_c(target_text, txt_clean, k)
        except Exception as e:
            print("[LOCAL COMPARE ERROR]", fpath, e)
            sim = 0.0
        results.append({
            "title": os.path.basename(fpath),
            "similarity": round(float(sim) * 100, 2),
            "url": None
        })
    results.sort(key=lambda x: x["similarity"], reverse=True)
    return results[:top_n]


# ==========================================================
# Main analysis endpoints
# ==========================================================
@app.route("/analyze", methods=["POST"])
def analyze():
    files = request.files.getlist("file")
    if not files:
        return jsonify({"error": "no files uploaded"}), 400

    try:
        k = int(request.form.get("k", K_DEFAULT))
    except:
        k = K_DEFAULT

    try:
        core_results = int(request.form.get("core_results", MAX_CORE_RESULTS))
    except:
        core_results = MAX_CORE_RESULTS

    all_results = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(handle_single_upload, f, k, core_results) for f in files]
        for fut in as_completed(futures):
            name, res = fut.result()
            all_results[name] = res

    return jsonify({"results": all_results})


def handle_single_upload(upload_file, k, core_results):
    filename = upload_file.filename or "uploaded"
    print(f"[PROCESS] {filename}")

    # read and extract text
    data = upload_file.read()
    text = ""
    if data[:4] == b"%PDF" or filename.lower().endswith(".pdf"):
        try:
            doc = fitz.open(stream=data, filetype="pdf")
            text = "\n".join([p.get_text() for p in doc])
        except Exception as e:
            print("[PDF EXTRACT ERROR]", e)
            text = data.decode("utf-8", errors="ignore")
    else:
        text = data.decode("utf-8", errors="ignore")

    target_clean = clean_text(text)
    if not target_clean.strip():
        return filename, {"error": "empty text after extraction"}

    # Build query candidates
    words = [w for w in target_clean.split() if len(w) > 3]
    freq = {}
    for w in words:
        freq[w] = freq.get(w, 0) + 1
    top_tokens = sorted(freq.keys(), key=lambda x: freq[x], reverse=True)
    top_tokens = [t for t in top_tokens if len(t) > 4]

    query_candidates = []
    first_chunk = " ".join(target_clean.split()[:50])
    if len(first_chunk.strip()) > 10:
        query_candidates.append(first_chunk)
    if top_tokens:
        query_candidates.append(" ".join(top_tokens[:12]))
    query_candidates.append(filename)
    # dedupe
    seen = set()
    query_candidates = [q for q in query_candidates if not (q in seen or seen.add(q))]

    # Search CORE
    core_items = []
    for q in query_candidates:
        print(f"[CORE] trying query (tokens={len(q.split())}): '{q[:180]}'")
        core_items = core_search(q, page_size=core_results)
        if core_items:
            print(f"[CORE] got {len(core_items)} items for candidate query.")
            break
        else:
            print("[CORE] no items for this candidate; trying next.")

    # Build candidates from CORE items (use URLs or abstracts/titles)
    candidates = []
    with ThreadPoolExecutor(max_workers=4) as dpool:
        fut_map = {}
        for it in core_items:
            urls = it.get("urls", []) or []
            if urls:
                # try all urls, but prefer the first that produces text
                for u in urls:
                    cache_path = os.path.join(CACHE_DIR, safe_filename(u))
                    if os.path.exists(cache_path):
                        try:
                            with open(cache_path, "r", encoding="utf-8") as fh:
                                extracted = fh.read()
                            candidates.append({"title": it.get("title", ""), "text": clean_text(extracted), "url": u})
                            break
                        except Exception as e:
                            print("[CACHE READ ERROR]", cache_path, e)
                    else:
                        # schedule fetch
                        fut_map[dpool.submit(fetch_and_extract_text, u)] = (it, u, cache_path)
            else:
                # no urls -> use abstract or title
                abstract = it.get("abstract", "")
                if abstract and len(abstract) > 20:
                    candidates.append({"title": it.get("title", ""), "text": clean_text(abstract), "url": None})
                else:
                    # fallback to title text
                    title_text = it.get("title", "")
                    if title_text:
                        candidates.append({"title": it.get("title", ""), "text": clean_text(title_text), "url": None})

        # collect fetch results
        for fut in as_completed(fut_map):
            it, u, cache_path = fut_map[fut]
            extracted = fut.result()
            if extracted and len(extracted.strip()) > 20:
                try:
                    with open(cache_path, "w", encoding="utf-8") as fh:
                        fh.write(extracted)
                except Exception as e:
                    print("[CACHE WRITE ERROR]", cache_path, e)
                candidates.append({"title": it.get("title", ""), "text": clean_text(extracted), "url": u})
            else:
                abstract = it.get("abstract", "")
                if abstract and len(abstract) > 20:
                    candidates.append({"title": it.get("title", ""), "text": clean_text(abstract), "url": None})
                else:
                    candidates.append({"title": it.get("title", ""), "text": clean_text(it.get("title", "")), "url": None})

    # If no candidates from CORE, fall back to local corpus (guarantee at least one result)
    if not candidates:
        print(f"[PROCESS] No candidates from CORE for {filename}. Falling back to local_corpus.")
        local_results = compare_with_local_corpus(target_clean, k, top_n=1)
        if local_results:
            print(f"[LOCAL] returning top local match: {local_results[0]}")
            return filename, local_results
        else:
            print("[LOCAL] no files in local_corpus or all failed.")
            return filename, []

    # Compute similarity for all candidates using C library in parallel
    comp_results = []
    with ThreadPoolExecutor(max_workers=WORKERS) as cp:
        futs = [
            cp.submit(run_compare, target_clean, cand["text"], k, cand.get("title", "unknown"), cand.get("url"))
            for cand in candidates
        ]
        for f in as_completed(futs):
            try:
                comp_results.append(f.result())
            except Exception as e:
                print("[COMPARE FUT ERROR]", e)

    comp_results.sort(key=lambda x: x["similarity"], reverse=True)
    # Optionally return only top N (for UI keep a few)
    top_n = min(10, len(comp_results))
    return filename, comp_results[:top_n]


def run_compare(target_text, ref_text, k, title, url):
    """Compute similarity via C lib and return normalized result object."""
    try:
        sim = compute_similarity_c(target_text, ref_text, k)
        return {"title": title or "unknown", "similarity": round(sim * 100, 2), "url": url}
    except Exception as e:
        print("[COMPARE ERROR]", e)
        traceback.print_exc()
        return {"title": title or "unknown", "similarity": 0.0, "url": url}


# ==========================================================
# Debug route
# ==========================================================
@app.route("/debug_core", methods=["GET"])
def debug_core():
    q = request.args.get("q", "machine learning")
    page_size = int(request.args.get("pageSize", 3))
    try:
        res = core_search(q, page_size=page_size)
        return jsonify({"query": q, "results_count": len(res), "sample": res[:page_size]})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    



# ==========================================================
# Main
# ==========================================================
if __name__ == "__main__":
    print(f"✅ Backend running on http://127.0.0.1:{PORT}")
    print("🔹 Ready to receive files for plagiarism analysis.")
    app.run(host="0.0.0.0", port=PORT, debug=True)


