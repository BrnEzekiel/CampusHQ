import os, io, asyncio, json, re, time, random, base64
from datetime import date, timedelta, datetime
from asyncio import Lock

import aiohttp
from dotenv import load_dotenv
from pdf2image import convert_from_bytes
from PyPDF2 import PdfReader

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload, MediaIoBaseUpload
from PIL import Image
import pytesseract

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultArticle, InputTextMessageContent
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
    InlineQueryHandler,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from uuid import uuid4
from zoneinfo import ZoneInfo

# ─── CONFIG ────────────────────────────────────────────────────────────────────
load_dotenv()

# Load credentials from environment variables if they exist
if 'GOOGLE_CREDS_BASE64' in os.environ:
    creds_b64 = os.environ['GOOGLE_CREDS_BASE64']
    with open('credentials.json', 'wb') as f:
        f.write(base64.b64decode(creds_b64))

if 'GOOGLE_TOKEN_BASE64' in os.environ:
    token_b64 = os.environ['GOOGLE_TOKEN_BASE64']
    with open('token.json', 'wb') as f:
        f.write(base64.b64decode(token_b64))

TOKEN = os.getenv("BOT_TOKEN")
FOLDER_ID = os.getenv("FOLDER_ID")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
CHANNEL_ID = "@kirinyagauniverse"
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing in .env")


SCOPES = ["https://www.googleapis.com/auth/drive"]
SEARCH_COOLDOWN = 5
AI_DAILY_LIMIT_FREE = 10
AI_DAILY_LIMIT_PREMIUM = 50
AI_CHUNK_SIZE = 2000
HISTORY_PAGE_SIZE = 5 # New constant for history pagination

db_lock = Lock()
user_last_search = {}
user_search_results = {}
DB_FILE_ID = None

# ─── DATABASE ──────────────────────────────────────────────────────────────────
DEFAULT_DB = {
    "users": {},
    "downloads": 0,
    "ai_usage": {},
    "pdf_ai_cache": {},
    "history": {},
    "last_interaction": {},
    "file_downloads": {},
    "custom_welcome_message": None,
    "blocked_users": [],
    "feedback_messages": [],
    "file_tags": {},
    "conversation_history": {},
    "document_index": {},
    "ai_persona": {},
    "short_links": {},
}

def get_db_file_id(service):
    global DB_FILE_ID
    if DB_FILE_ID:
        return DB_FILE_ID

    q = f"'{FOLDER_ID}' in parents and name='db.json' and trashed=false"
    res = service.files().list(q=q, fields="files(id)", corpora="allDrives", includeItemsFromAllDrives=True, supportsAllDrives=True).execute()
    files = res.get("files", [])
    if files:
        DB_FILE_ID = files[0]["id"]
        return DB_FILE_ID
    return None

def download_db_from_drive(service):
    file_id = get_db_file_id(service)
    if not file_id:
        return None
    
    try:
        req = service.files().get_media(fileId=file_id, supportsAllDrives=True)
        fh = io.BytesIO()
        downloader = MediaIoBaseDownload(fh, req)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        fh.seek(0)
        return json.load(fh)
    except Exception as e:
        print(f"Error downloading db.json from Drive: {e}")
        return None

def upload_db_to_drive(service, db_content):
    global DB_FILE_ID
    fh = io.BytesIO(json.dumps(db_content, indent=2).encode('utf-8'))
    media = MediaIoBaseUpload(fh, mimetype='application/json', resumable=True)
    
    if DB_FILE_ID:
        service.files().update(fileId=DB_FILE_ID, media_body=media, supportsAllDrives=True).execute()
    else:
        file_metadata = {'name': 'db.json', 'parents': [FOLDER_ID]}
        file = service.files().create(body=file_metadata, media_body=media, fields='id', supportsAllDrives=True).execute()
        DB_FILE_ID = file.get("id")

def load_db():
    db_path = "db.json"
    if os.environ.get("RENDER"): # Check if running on Render
        drive_service = get_drive_service()
        data = download_db_from_drive(drive_service)
        if data:
            # Save a local copy for the session
            with open(db_path, "w") as f:
                json.dump(data, f, indent=2)
        else: # Not found on drive or error, create default and upload
            data = DEFAULT_DB.copy()
            with open(db_path, "w") as f:
                json.dump(data, f, indent=2)
            upload_db_to_drive(drive_service, data)
    elif os.path.exists(db_path):
        with open(db_path) as f:
            data = json.load(f)
    else:
        data = DEFAULT_DB.copy()
        with open(db_path, "w") as f:
            json.dump(data, f, indent=2)

    for k, v in DEFAULT_DB.items():
        data.setdefault(k, v)
    return data

def save_db(db):
    with open("db.json", "w") as f:
        json.dump(db, f, indent=2)
    if os.environ.get("RENDER"):
        drive_service = get_drive_service()
        upload_db_to_drive(drive_service, db)

def normalize_user(db, uid, username=None):
    if uid not in db["users"] or isinstance(db["users"], str):
        db["users"][uid] = {"username": username or uid, "tier": "free"}
    else:
        db["users"][uid].setdefault("tier", "free")
        if username:
            db["users"][uid].setdefault("username", username)
    db["users"][uid]["last_interaction"] = datetime.now().isoformat()
    return db["users"][uid]

def is_user_blocked(uid: str) -> bool:
    db = load_db()
    return uid in db.get("blocked_users", [])

# ─── GOOGLE DRIVE ───────────────────────────────────────────────────────────────
def get_drive_service():
    creds = None
    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                print(f"Error refreshing token: {e}. Authentication is required.")
                return None # Cannot proceed without valid credentials on a server
        else:
            # This path should ideally not be hit on the server if env vars are set up
            if os.path.exists("credentials.json"):
                print("credentials.json exists, but token is invalid and cannot be refreshed.")
            else:
                print("FATAL: token.json and credentials.json are missing.")
            return None # No credentials, no service

    return build("drive", "v3", credentials=creds, static_discovery=False)

# ─── AI CORE ────────────────────────────────────────────────────────────────────
async def list_gemini_models():
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
    headers = {"Content-Type": "application/json"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as r:
                data = await r.json()
                if "models" not in data:
                    print(f"Error listing Gemini models: {json.dumps(data, indent=2)}")
                    return []
                
                available_models = []
                for model in data["models"]:
                    if "supportedGenerationMethods" in model and "generateContent" in model["supportedGenerationMethods"]:
                        available_models.append(model["name"])
                return available_models
    except Exception as e:
        print(f"Error listing Gemini models: {e}")
        return []

async def ask_ai(messages: list, uid: str = None) -> str:
    headers = {
        "Content-Type": "application/json",
    }
    
    # Gemini API uses a different message format
    # The first message is the system prompt.
    system_message_content = "You are a helpful academic assistant for university students."
    if uid:
        async with db_lock:
            db = load_db()
            user_data = db["users"].get(uid, {})
            persona = user_data.get("ai_persona", "default")
        
        if persona == "formal":
            system_message_content = "You are a highly formal and academic assistant, using precise language and structured arguments."
        elif persona == "casual":
            system_message_content = "You are a friendly and approachable academic assistant, explaining concepts in a relaxed and easy-to-understand manner."
        elif persona == "socratic":
            system_message_content = "You are a Socratic academic assistant, guiding students to discover answers through thoughtful questions rather than providing direct solutions."
        # Add more persona descriptions as needed

    # Prepend the system message to the provided messages
    # Gemini does not have a "system" role. System instructions are typically provided
    # as the first user turn in a multi-turn conversation.
    # We will treat the initial system message as a user message for the API.
    # Any assistant messages from the history should have the role 'model'
    processed_messages = []

    # Add the system message as the first user turn
    processed_messages.append({"role": "user", "parts": [{"text": system_message_content}]})

    for msg in messages:
        role = msg["role"]
        # Convert 'assistant' role to 'model' for Gemini
        if role == "assistant":
            role = "model"
        # Skip any other 'system' roles that might be in the history if not first
        # This check prevents accidental duplicate system messages if they were already in 'messages'
        if role == "system" and msg["content"] == system_message_content and len(processed_messages) > 1:
            continue
        
        processed_messages.append({
            "role": role,
            "parts": [{"text": msg["content"]}]
        })

    payload = {
        "contents": processed_messages,
        "generationConfig": {
            "maxOutputTokens": AI_CHUNK_SIZE
        }
    }
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent?key={GEMINI_API_KEY}",
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=60)
            ) as r:
                data = await r.json()
                if "candidates" not in data:
                    print(f"Gemini API Error Response: {json.dumps(data, indent=2)}")
                    return f"⚠️ AI temporarily unavailable: {data.get('error', {}).get('message','Unknown error')}"
                return data["candidates"][0]["content"]["parts"][0]["text"]
    except asyncio.TimeoutError:
        print(f"AI Timeout Error for messages: {messages}")
        return "⏳ AI took too long to respond. Try again."
    except Exception as e:
        print(f"AI General Error for messages '{messages}': {e}")
        return f"⚠️ AI error: {e}"

async def ai_search_documents(user_query: str, uid: str, limit: int = 5) -> list:
    print(f"Performing AI-powered document search for query: {user_query}")
    relevant_fids = []
    
    async with db_lock:
        db = load_db()
        document_index = db.get("document_index", {})

    if not document_index:
        print("Document index is empty. AI search cannot be performed.")
        return []

    # Prepare document snippets for AI processing
    # Prioritize documents where the name contains the query
    potential_documents = []
    for fid, doc_data in document_index.items():
        if user_query.lower() in doc_data["name"].lower():
            potential_documents.append((fid, doc_data["name"], doc_data["text_content"]))
    
    # Add other documents up to a certain total to broaden search,
    # but be mindful of AI context window
    other_docs_added = 0
    for fid, doc_data in document_index.items():
        if (fid, doc_data["name"], doc_data["text_content"]) not in potential_documents and other_docs_added < 10: # Limit to 10 other docs
            potential_documents.append((fid, doc_data["name"], doc_data["text_content"]))
            other_docs_added += 1

    if not potential_documents:
        print("No potential documents found for AI to consider.")
        return []

    # Construct the AI prompt
    # The AI needs to be told to return a list of document IDs if found.
    ai_prompt_messages = []
    
    document_list_for_ai = ""
    for idx, (fid, name, content) in enumerate(potential_documents):
        document_list_for_ai += f"Document ID: {fid}\nDocument Name: {name}\nContent Excerpt: {content[:500]}...\n\n" # Limit content for AI
    
    user_query_for_ai = (
        f"Based on the following academic documents, which ones are most relevant to the query: '{user_query}'?\n"
        f"Provide only the Document IDs, separated by commas.\n\n"
        f"Available Documents:\n{document_list_for_ai}\n"
        f"Relevant Document IDs (comma-separated):"
    )
    ai_prompt_messages.append({"role": "user", "content": user_query_for_ai})

    try:
        ai_response = await ask_ai(ai_prompt_messages, uid=uid)
        print(f"AI response for document search: {ai_response}")
        
        # Parse AI response for FIDs
        # The AI should output comma-separated FIDs
        # Use regex to find potential FIDs in the response
        fids_in_response = re.findall(r'[a-zA-Z0-9_-]{33}', ai_response) # Google Drive FIDs are typically 33 chars long
        
        for fid in fids_in_response:
            if fid in document_index and fid not in relevant_fids:
                relevant_fids.append(fid)
            if len(relevant_fids) >= limit:
                break

    except Exception as e:
        print(f"Error during AI document search: {e}")
        return []

    return relevant_fids[:limit]

def ai_allowed(uid: str) -> bool:
    db = load_db()
    normalize_user(db, uid)
    today = str(date.today())
    db["ai_usage"].setdefault(uid, {}).setdefault(today, 0)
    tier = db["users"].get(uid, {}).get("tier", "free")
    limit = AI_DAILY_LIMIT_PREMIUM if tier == "premium" else AI_DAILY_LIMIT_FREE
    return db["ai_usage"][uid][today] < limit

def ai_log(uid: str):
    db = load_db()
    normalize_user(db, uid)
    today = str(date.today())
    db["ai_usage"].setdefault(uid, {}).setdefault(today, 0)
    db["ai_usage"][uid][today] += 1
    save_db(db)

# ─── PDF UTILITIES ──────────────────────────────────────────────────────────────
def extract_pdf_text(pdf_bytes, pages=3):
    text_content = []
    
    # Extract text using PyPDF2 (for native text layers)
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        for i in range(min(pages, len(reader.pages))):
            page_text = reader.pages[i].extract_text()
            if page_text:
                text_content.append(page_text)
    except Exception as e:
        print(f"Error extracting text with PyPDF2: {e}")

    # OCR for images using pytesseract, if PyPDF2 didn't get much text
    if not text_content or len("".join(text_content)) < 100: # Heuristic to decide if OCR is needed
        try:
            images = convert_from_bytes(pdf_bytes, first_page=1, last_page=pages, dpi=300)
            for image in images:
                try:
                    ocr_text = pytesseract.image_to_string(image)
                    if ocr_text.strip():
                        text_content.append(ocr_text.strip())
                except Exception as e:
                    print(f"Error during OCR processing: {e}")
        except Exception as e:
            print(f"Error converting PDF to images for OCR: {e}")

    combined_text = "\n".join(text_content)
    return combined_text[:6000] # Cap the length to prevent excessively long AI prompts

def gen_hd_preview(pdf_bytes):
    try:
        images = convert_from_bytes(pdf_bytes, first_page=1, last_page=1, dpi=200)
        buf = io.BytesIO()
        images[0].save(buf, format="JPEG", quality=90)
        buf.seek(0)
        return buf
    except Exception:
        return None

def prettify_ai_text(text: str) -> str:
    text = text.replace("`", "")
    text = text.replace("→", "→")
    text = re.sub(r"\n\s*\n", "\n", text)
    return text

async def translate_text(text: str, target_language: str = "English", uid: str = None) -> str:
    messages = [{"role": "user", "content": f"Translate the following text to {target_language}:\n{text}"}]
    translated_text = await ask_ai(messages, uid=uid)
    return translated_text

async def extract_key_concepts(text: str, uid: str = None) -> str:
    messages = [{"role": "user", "content": f"Identify and list the key concepts and terms from the following academic content:\n{text}"}]
    key_concepts = await ask_ai(messages, uid=uid)
    return key_concepts

async def generate_citation(text: str, style: str = "APA", uid: str = None) -> str:
    messages = [{"role": "user", "content": f"Generate a {style} style academic citation for the following content. If additional information is needed, ask for it:\n{text}"}]
    citation = await ask_ai(messages, uid=uid)
    return citation

async def generate_quiz(text: str, uid: str = None) -> str:
    messages = [{"role": "user", "content": f"""Generate a multiple-choice quiz with 4 options and the correct answer based on the following academic content.
Please format the quiz using Markdown. Each question should be numbered. Each option should be lettered (a, b, c, d). The correct answer should be clearly marked, e.g., \"Correct Answer: (b)\".\n\nAcademic Content:\n{text}
"""}]
    quiz_text = await ask_ai(messages, uid=uid)
    return quiz_text

async def get_recommendations(uid: str, current_fid: str = None, limit: int = 3) -> list:
    print(f"Generating AI-powered recommendations for user {uid}, current FID: {current_fid}")
    recommended_fids = []

    async with db_lock:
        db = load_db()
        document_index = db.get("document_index", {})
        user_data = db["users"].get(uid, {})
        user_conversation_history = db["conversation_history"].get(uid, [])
        last_search_query = user_data.get("last_search_query")
    
    if not document_index:
        print("Document index is empty. Recommendations cannot be generated.")
        return []

    # Prepare context for AI
    context_for_ai = ""
    if current_fid and current_fid in document_index:
        context_for_ai += f"User is currently viewing: {document_index[current_fid]['name']}\n"
        context_for_ai += f"Content excerpt: {document_index[current_fid]['text_content'][:500]}...\n\n"
    if last_search_query:
        context_for_ai += f"User's last search query: {last_search_query}\n\n"
    if user_conversation_history:
        recent_ai_interaction = ""
        # Get last few turns of conversation
        for msg in user_conversation_history[-4:]: # Last 4 messages
            recent_ai_interaction += f"{msg['role'].capitalize()}: {msg['content'][:200]}...\n"
        context_for_ai += f"Recent conversation:\n{recent_ai_interaction}\n"

    if not context_for_ai:
        print("Not enough context to generate meaningful recommendations.")
        return []

    # Prepare list of other documents for AI to consider
    other_documents_for_ai = ""
    candidate_docs = []
    for fid, doc_data in document_index.items():
        if fid != current_fid: # Don't recommend the current document
            candidate_docs.append((fid, doc_data["name"], doc_data["text_content"]))
    
    # Shuffle and pick a few to avoid context window overflow
    random.shuffle(candidate_docs)
    for i, (fid, name, content) in enumerate(candidate_docs):
        if i >= 10: # Limit candidate documents to avoid excessive tokens
            break
        other_documents_for_ai += f"Document ID: {fid}\nDocument Name: {name}\nContent Excerpt: {content[:300]}...\n\n"

    if not other_documents_for_ai:
        print("No other documents available for recommendation.")
        return []

    ai_prompt_messages = []
    user_prompt_for_ai = (
        f"Based on the following user context, recommend up to {limit} academic documents from the list of available documents that are most relevant to the user's interests or current task. "
        f"Provide only the Document IDs, separated by commas.\n\n"
        f"User Context:\n{context_for_ai}\n"
        f"Available Documents:\n{other_documents_for_ai}\n"
        f"Recommended Document IDs (comma-separated):"
    )
    ai_prompt_messages.append({"role": "user", "content": user_prompt_for_ai})

    try:
        ai_response = await ask_ai(ai_prompt_messages)
        print(f"AI response for recommendations: {ai_response}")
        
        fids_in_response = re.findall(r'[a-zA-Z0-9_-]{33}', ai_response)
        
        for fid in fids_in_response:
            if fid in document_index and fid != current_fid and fid not in recommended_fids:
                recommended_fids.append(fid)
            if len(recommended_fids) >= limit:
                break

    except Exception as e:
        print(f"Error during AI recommendations: {e}")
        return []

    return relevant_fids[:limit]

async def check_plagiarism(text_to_check: str, limit_results: int = 3) -> str:
    print(f"Performing AI-powered plagiarism check for text: {text_to_check[:100]}...")
    
    async with db_lock:
        db = load_db()
        document_index = db.get("document_index", {})

    if not document_index:
        return "⚠️ Document index is empty. Cannot perform plagiarism check."

    # Prepare document snippets for AI comparison
    documents_for_ai = ""
    candidate_docs = []
    for fid, doc_data in document_index.items():
        candidate_docs.append((fid, doc_data["name"], doc_data["text_content"]))
    
    # Shuffle and pick a few to avoid context window overflow
    random.shuffle(candidate_docs)
    for i, (fid, name, content) in enumerate(candidate_docs):
        if i >= 10: # Limit candidate documents to avoid excessive tokens
            break
        documents_for_ai += f"Document ID: {fid}\nDocument Name: {name}\nContent Excerpt: {content[:500]}...\n\n" # Limit content for AI

    if not documents_for_ai:
        return "No documents available in the index for comparison."

    ai_prompt_messages = []
    user_prompt_for_ai = (
        f"Analyze the following text for potential plagiarism against the provided academic documents.\n"
        f"Report any sections that are highly similar or directly copied from the documents, specifying the Document ID and a brief excerpt from the source document.\n"
        f"If no significant plagiarism is found, state that.\n\n"
        f"Text to check:\n\"{text_to_check[:1000]}...\"\n\n" # Limit text to check for AI
        f"Academic Documents for comparison:\n{documents_for_ai}\n"
        f"Plagiarism Report:"
    )
    ai_prompt_messages.append({"role": "user", "content": user_prompt_for_ai})

    try:
        ai_response = await ask_ai(ai_prompt_messages)
        print(f"AI response for plagiarism check: {ai_response}")
        return ai_response
    except Exception as e:
        print(f"Error during AI plagiarism check: {e}")
        return f"⚠️ An error occurred during plagiarism check: {e}"

# ─── START ──────────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return

    # Check if the message is from a group chat and if the bot is mentioned
    if update.message.chat.type in ["group", "supergroup"] and not (context.bot.username in update.message.text or update.message.text.startswith('/start@' + context.bot.username)):
        return
    
    # Handle deep links for short links
    if context.args and context.args[0].startswith("shortlink_"):
        short_id = context.args[0].replace("shortlink_", "")
        async with db_lock:
            db = load_db()
            short_link_data = db["short_links"].get(short_id)
            if short_link_data:
                long_link = short_link_data["long_link"]
                short_link_data["clicks"] += 1
                save_db(db)
                await update.message.reply_html(f"Redirecting you to: <a href='{long_link}'>{long_link}</a>")
                return
            else:
                await update.message.reply_text("Invalid or expired short link.")
                return

    async with db_lock:
        db = load_db()
        normalize_user(db, uid, update.effective_user.username or update.effective_user.first_name)
        save_db(db)

    custom_message = await db_lock.acquire() and db.get("custom_welcome_message")
    db_lock.release()

    if custom_message:
        await update.message.reply_html(custom_message)
    else:
        await update.message.reply_html(
            "🏛 <b>KIRINYAGA UNIVERSE DIGITAL LIBRARY</b>\n\n"
            "Welcome! I'm your academic assistant. Here's how you can use me:\n\n"
            "📚 Send me a **unit name or code** to search for relevant academic resources in the digital library.\n"
            "🧠 After I send you a PDF, you can use the **AI Summary** or **AI Explain** buttons to get insights.\n"
            "📖 Use the /history command to see your recently accessed documents.\n"
            "💡 I'll also provide personalized recommendations based on your usage soon!\n\n"
            "Just send a search term to begin your academic journey!"
        )

async def send_files(update: Update, context: ContextTypes.DEFAULT_TYPE, files_to_send):
    uid = str(update.effective_user.id)
    service = await asyncio.to_thread(get_drive_service)
    
    for f in files_to_send:
        mime_type = f.get('mimeType')
        fh = io.BytesIO()
        file_name = f["name"]

        try:
            if mime_type == 'application/pdf':
                req = service.files().get_media(fileId=f["id"], supportsAllDrives=True)
                downloader = MediaIoBaseDownload(fh, req)
                done = False
                while not done:
                    _, done = await asyncio.to_thread(downloader.next_chunk)
                fh.seek(0)
            elif mime_type in ['application/vnd.google-apps.document', 'application/vnd.google-apps.spreadsheet', 'application/vnd.google-apps.presentation']:
                req = service.files().export_media(fileId=f["id"], mimeType='application/pdf')
                downloader = MediaIoBaseDownload(fh, req)
                done = False
                while not done:
                    _, done = await asyncio.to_thread(downloader.next_chunk)
                fh.seek(0)
                file_name += ".pdf" # Append .pdf to the filename
            else:
                print(f"Unsupported mime type in send_files: {mime_type}")
                continue

            text_excerpt = extract_pdf_text(fh.getvalue())

            async with db_lock:
                db = load_db()
                db["pdf_ai_cache"][f["id"]] = {"name": f["name"], "text_excerpt": text_excerpt}
                if uid not in db["history"]:
                    db["history"][uid] = []
                db["history"][uid].append(f["id"])
                db["users"][uid]["last_read_document"] = f["id"]
                save_db(db)

            buttons = InlineKeyboardMarkup([
                [InlineKeyboardButton("🧠 AI Summary", callback_data=f"select_summary_level_{f['id']}"),
                 InlineKeyboardButton("💡 AI Explain", callback_data=f"explain_{f['id']}")],
                [InlineKeyboardButton("🔑 Key Concepts", callback_data=f"key_concepts_{f['id']}"),
                 InlineKeyboardButton("📝 Citation", callback_data=f"select_citation_style_{f['id']}")],
                [InlineKeyboardButton("✨ Related Docs", callback_data=f"get_recommendations_{f['id']}"),
                 InlineKeyboardButton("🕵️ Plagiarism Check", callback_data=f"plagiarism_check_{f['id']}"),
                 InlineKeyboardButton("❓ AI Quiz", callback_data=f"quiz_{f['id']}")]
            ])

            preview = gen_hd_preview(fh.getvalue())
            created_time = f.get('createdTime')
            modified_time = f.get('modifiedTime')
            
            pdf_page_count = 0
            try:
                reader = PdfReader(io.BytesIO(fh.getvalue()))
                pdf_page_count = len(reader.pages)
            except Exception as e:
                print(f"Could not get page count for {f['name']}: {e}")

            caption = (
                f"📄 <b>{f['name']}</b>\n"
                f"📦 Size: {round(int(f.get('size',0))/1048576,2) if f.get('size') else 'N/A'} MB\n"
                f"🔗 <a href='{f.get('webViewLink')}'>Drive Link</a>\n"
            )
            if pdf_page_count > 0:
                caption += f"📖 Pages: {pdf_page_count}\n"
            if created_time:
                caption += f"📅 Created: {created_time[:10]} \n"
            if modified_time:
                caption += f"✍️ Modified: {modified_time[:10]} \n"
            caption += f"📖 Excerpt:\n{text_excerpt[:300]}..."

            if preview:
                await context.bot.send_photo(update.effective_chat.id, preview, caption=caption, parse_mode="HTML", reply_markup=buttons)
            
            fh.seek(0)
            await context.bot.send_document(update.effective_chat.id, fh, filename=file_name, caption=f"📄 {file_name}", disable_notification=True)

            if CHANNEL_ID:
                try:
                    if preview:
                        preview.seek(0)
                        await context.bot.send_photo(CHANNEL_ID, preview, caption=caption, parse_mode="HTML")
                    
                    fh.seek(0)
                    await context.bot.send_document(CHANNEL_ID, fh, filename=file_name, caption=f"📄 {file_name}")
                except Exception as e:
                    print(f"Failed to send to channel {CHANNEL_ID}: {e}")

            async with db_lock:
                db = load_db()
                db["downloads"] += 1
                db["file_downloads"].setdefault(f["id"], 0)
                db["file_downloads"][f["id"]] += 1
                save_db(db)

        except Exception as e:
            print(f"Error processing file {f['id']} ({f['name']}): {e}")
            await context.bot.send_message(update.effective_chat.id, f"❌ An error occurred while processing {f['name']}.")

async def history(update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0):
    # Check if the message is from a group chat and if the bot is mentioned
    if update.effective_chat.type in ["group", "supergroup"] and update.message and not (context.bot.username in update.message.text):
        return
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return
    async with db_lock:
        db = load_db()
        normalize_user(db, uid, update.effective_user.username or update.effective_user.first_name)
        
        user_history = db["history"].get(uid, [])
        if not user_history:
            await context.bot.send_message(update.effective_chat.id, "📚 Your history is empty. Start searching for academic resources!")
            return

        # Get unique and most recent files
        unique_history = []
        seen_fids = set()
        for fid in reversed(user_history):
            if fid not in seen_fids:
                unique_history.append(fid)
                seen_fids.add(fid)
        
        total_pages = (len(unique_history) + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE
        current_page_fids = unique_history[page * HISTORY_PAGE_SIZE:(page + 1) * HISTORY_PAGE_SIZE]
        
        if not current_page_fids:
            await context.bot.send_message(update.effective_chat.id, "No more history to display on this page.")
            return

        message_parts = [f"📚 <b>Your History (Page {page + 1}/{total_pages}):</b>\n"]
        service = await asyncio.to_thread(get_drive_service)

        for fid in current_page_fids:
            file_name = db["pdf_ai_cache"].get(fid, {}).get("name")
            text_excerpt = db["pdf_ai_cache"].get(fid, {}).get("text_excerpt", "No excerpt available.")
            if not file_name:
                try:
                    file_metadata = await asyncio.to_thread(lambda: service.files().get(fileId=fid, fields="name", supportsAllDrives=True).execute())
                    file_name = file_metadata.get("name", "Unknown File")
                    db["pdf_ai_cache"].setdefault(fid, {})["name"] = file_name
                except Exception:
                    file_name = "Unknown File (ID: " + fid[:5] + "...)"
            message_parts.append(f"- <b>{file_name}</b> (ID: <code>{fid}</code>)\n   <i>Excerpt: {text_excerpt[:100]}...</i>")
        
        keyboard = []
        if page > 0:
            keyboard.append(InlineKeyboardButton("⬅️ Previous", callback_data=f"history_page_{page - 1}"))
        if (page + 1) < total_pages:
            keyboard.append(InlineKeyboardButton("Next ➡️", callback_data=f"history_page_{page + 1}"))
        
        reply_markup = InlineKeyboardMarkup([keyboard]) if keyboard else None
        
        save_db(db)
        await context.bot.send_message(
            update.effective_chat.id,
            "\n".join(message_parts),
            parse_mode="HTML",
            reply_markup=reply_markup
        )

async def perform_search(query: str, uid: str):
    original_query = query
    modified_time_filter = ""

    search_operator = "contains"
    if query.startswith('"') and query.endswith('"'):
        query = query.strip('"')
        search_operator = "="

    recent_match = re.search(r"recent:(\d+)", query)
    if recent_match:
        days = int(recent_match.group(1))
        date_threshold = datetime.now() - timedelta(days=days)
        modified_time_filter = f" and modifiedTime > '{date_threshold.isoformat()}Z'"
        query = re.sub(r"recent:\d+", "", query).strip()
    
    ai_found_files = []
    ai_relevant_fids = await ai_search_documents(original_query, uid, limit=5)
    if ai_relevant_fids:
        service = await asyncio.to_thread(get_drive_service)
        for fid in ai_relevant_fids:
            try:
                file_metadata = await asyncio.to_thread(lambda: service.files().get(
                    fileId=fid,
                    fields="id,name,mimeType,size,webViewLink,createdTime,modifiedTime",
                    supportsAllDrives=True
                ).execute())
                ai_found_files.append(file_metadata)
            except Exception as e:
                print(f"Error fetching metadata for AI-found file {fid}: {e}")
    
    if ai_found_files:
        return ai_found_files
    
    service = await asyncio.to_thread(get_drive_service)
    q = (f"'{FOLDER_ID}' in parents and "
         f"name {search_operator} '{query}' and "
         f"(mimeType='application/pdf' or "
         f"mimeType='application/vnd.google-apps.document' or "
         f"mimeType='application/vnd.google-apps.spreadsheet' or "
         f"mimeType='application/vnd.google-apps.presentation') and trashed=false{modified_time_filter}")

    files, token = [], None
    while True:
        res = await asyncio.to_thread(lambda: service.files().list(
            q=q,
            fields="nextPageToken, files(id,name,mimeType,size,webViewLink,createdTime,modifiedTime)",
            pageSize=50,
            pageToken=token,
            corpora="allDrives",
            includeItemsFromAllDrives=True,
            supportsAllDrives=True
        ).execute())
        files.extend(res.get("files", []))
        token = res.get("nextPageToken")
        if not token:
            break
    return files

async def search_files(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return

    if update.message.chat.type in ["group", "supergroup"] and not context.bot.username in update.message.text:
        return

    if uid in user_last_search and time.time() - user_last_search[uid] < SEARCH_COOLDOWN:
        remaining_time = int(SEARCH_COOLDOWN - (time.time() - user_last_search[uid]))
        await update.message.reply_text(f"Please wait {remaining_time} seconds before searching again to prevent system overload.")
        return
    user_last_search[uid] = time.time()

    query = update.message.text.strip()
    original_query = query
    
    status = await update.message.reply_text(f"🔎 Searching academic vault for <b>{original_query}</b>...", parse_mode="HTML")

    # Clear conversation history for this user before searching
    async with db_lock:
        db = load_db()
        if uid in db["conversation_history"]:
            db["conversation_history"][uid] = []
            save_db(db) # Save immediately after clearing history

    files = await perform_search(query, uid)

    await status.delete()
    if not files:
        await update.message.reply_text("❌ No academic resources found.")
        return
    
    user_search_results[uid] = files
    async with db_lock:
        db = load_db()
        db["users"][uid]["last_search_query"] = original_query
        save_db(db)
    await send_files(update, context, files)




async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return

    doc = update.message.document
    if doc.mime_type != 'application/pdf':
        await update.message.reply_text("I can only accept PDF files at the moment.")
        return
        
    await update.message.reply_text("📥 Processing your PDF upload...")

    try:
        file_id = doc.file_id
        new_file = await context.bot.get_file(file_id)
        
        # Download the file to a buffer
        file_buffer = io.BytesIO()
        await new_file.download_to_memory(file_buffer)
        file_buffer.seek(0)
        
        # Upload to Google Drive
        service = await asyncio.to_thread(get_drive_service)
        media = MediaIoBaseUpload(file_buffer, mimetype='application/pdf', resumable=True)
        file_metadata = {'name': doc.file_name, 'parents': [FOLDER_ID]}
        
        request = service.files().create(media_body=media, body=file_metadata, fields='id', supportsAllDrives=True)
        response = await asyncio.to_thread(request.execute)
        uploaded_file_id = response.get('id')

        await update.message.reply_text(f"✅ Your file '{doc.file_name}' has been successfully uploaded to the library and is now being indexed.")

        # Trigger indexing for the new file
        await build_document_index()
        
    except Exception as e:
        print(f"Error handling document upload: {e}")
        await update.message.reply_text("❌ An error occurred while uploading your file. Please try again later.")


async def build_document_index(context: ContextTypes.DEFAULT_TYPE = None):
    print("Building document index...")
    service = await asyncio.to_thread(get_drive_service)
    q = (f"'{FOLDER_ID}' in parents and "
         f"(mimeType='application/pdf' or "
         f"mimeType='application/vnd.google-apps.document' or "
         f"mimeType='application/vnd.google-apps.spreadsheet' or "
         f"mimeType='application/vnd.google-apps.presentation') and trashed=false")

    indexed_count = 0
    start_time = time.time()

    files, token = [], None
    while True:
        res = await asyncio.to_thread(lambda: service.files().list(
            q=q,
            fields="nextPageToken, files(id,name,mimeType,size)",
            pageSize=100,
            pageToken=token,
            corpora="allDrives",
            includeItemsFromAllDrives=True,
            supportsAllDrives=True
        ).execute())
        files.extend(res.get("files", []))
        token = res.get("nextPageToken")
        if not token:
            break

    total_files = len(files)
    if total_files == 0:
        print("No processable files found in the specified Google Drive folder.")
        return

    async with db_lock:
        db = load_db()
        db["document_index"] = db.get("document_index", {})
        save_db(db)

    print("Starting to iterate through files...")
    for i, f in enumerate(files):
        fid = f["id"]
        file_name = f["name"]
        
        async with db_lock:
            db = load_db()
            if fid in db["document_index"] and db["document_index"][fid].get("status") != "failed":
                continue

        print(f"Indexing file {i+1}/{total_files}: {file_name} ({fid})")
        
        try:
            mime_type = f.get("mimeType")
            pdf_bytes = None
            fh = io.BytesIO()

            if mime_type == 'application/pdf':
                req = service.files().get_media(fileId=fid, supportsAllDrives=True)
                downloader = MediaIoBaseDownload(fh, req)
                done = False
                while not done:
                    _, done = await asyncio.to_thread(downloader.next_chunk)
                fh.seek(0)
                pdf_bytes = fh.getvalue()
            elif mime_type in ['application/vnd.google-apps.document', 'application/vnd.google-apps.spreadsheet', 'application/vnd.google-apps.presentation']:
                req = service.files().export_media(fileId=fid, mimeType='application/pdf')
                downloader = MediaIoBaseDownload(fh, req)
                done = False
                while not done:
                    _, done = await asyncio.to_thread(downloader.next_chunk)
                fh.seek(0)
                pdf_bytes = fh.getvalue()

            if pdf_bytes:
                print(f"  - File downloaded/exported, extracting text...")
                text_excerpt = extract_pdf_text(pdf_bytes, pages=10)
                print(f"  - Text extracted, saving to DB...")
                
                async with db_lock:
                    db = load_db()
                    db["document_index"][fid] = {
                        "name": file_name,
                        "text_content": text_excerpt,
                        "indexed_time": datetime.now().isoformat(),
                        "status": "indexed"
                    }
                    save_db(db)
                indexed_count += 1
                print(f"  - Saved to DB.")
            else:
                print(f"  - Skipping file with unsupported mimeType: {mime_type}")

        except Exception as e:
            print(f"Error indexing file {file_name} ({fid}): {e}")
            async with db_lock:
                db = load_db()
                db["document_index"][fid] = {
                    "name": file_name,
                    "status": "failed",
                    "error": str(e),
                    "indexed_time": datetime.now().isoformat()
                }
                save_db(db)
            if context and hasattr(context, 'job') and context.job.chat_id:
                try:
                    await context.bot.send_message(context.job.chat_id, f"Error indexing file {file_name}: {e}")
                except Exception:
                    pass
    
    end_time = time.time()
    duration = end_time - start_time
    print(f"Document indexing complete. Indexed {indexed_count} new files in {duration:.2f} seconds.")
    if context and hasattr(context, 'job') and context.job.chat_id:
        await context.bot.send_message(context.job.chat_id, f"Document indexing complete. Indexed {indexed_count} new files in {duration:.2f} seconds.")


# ─── CALLBACK HANDLER ───────────────────────────────────────────────────────────
async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    uid = str(query.from_user.id)
    if is_user_blocked(uid):
        return
    
    action, value = query.data.split("_", 1)

    if action == "history_page":
        page = int(value)
        await query.answer("⏳ Loading history page...")
        await history(query, context, page=page)
        return

    if action.startswith("translate_"):
        await query.answer("⏳ Translating AI response...")
        lang_code = action.split("_")[1]
        fid_to_translate = value

        async with db_lock:
            db = load_db()
            user_conversation_history = db["conversation_history"].get(uid, [])
            # Find the last AI response related to this fid (or the general last AI response)
            last_ai_response = ""
            # Iterate backwards to find the most recent AI response
            for msg in reversed(user_conversation_history):
                if msg["role"] == "assistant":
                    last_ai_response = msg["content"]
                    break
            
            if not last_ai_response:
                await query.message.reply_text("Could not find the previous AI response to translate.")
                return

        target_language_name = {"es": "Spanish", "fr": "French"}.get(lang_code, "English")
        translated_text = await translate_text(last_ai_response, target_language_name, uid=uid)
        
        await query.message.reply_text(f"Translated ({target_language_name}):\n{translated_text}")
        return

    if action == "select_summary_level":
        fid_for_summary = value
        summary_level_buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton("Brief", callback_data=f"summary_brief_{fid_for_summary}")],
            [InlineKeyboardButton("Detailed", callback_data=f"summary_detailed_{fid_for_summary}")],
            [InlineKeyboardButton("Executive", callback_data=f"summary_executive_{fid_for_summary}")]
        ])
        await query.message.reply_text("Choose summary level:", reply_markup=summary_level_buttons)
        return

    # Handle actual summary requests with different levels
    if action.startswith("summary_"):
        summary_level = action.split("_")[1] # brief, detailed, executive
        fid = value
        await query.answer(f"⏳ Generating {summary_level} summary...")

        if not ai_allowed(uid):
            await query.message.reply_text("⚠️ Daily AI limit reached or AI disabled.")
            return
        ai_log(uid)
        
        async with db_lock:
            db = load_db()
            pdf_data = db["pdf_ai_cache"].get(fid)
            if not pdf_data:
                await query.message.reply_text("⚠️ PDF content unavailable for AI processing.")
                return
            text_excerpt = pdf_data["text_excerpt"]

        user_prompt_for_ai = ""
        if summary_level == "brief":
            user_prompt_for_ai = f"Provide a brief summary of the following academic content:\n{text_excerpt}"
        elif summary_level == "detailed":
            user_prompt_for_ai = f"Provide a detailed summary of the following academic content:\n{text_excerpt}"
        elif summary_level == "executive":
            user_prompt_for_ai = f"Provide an executive summary, highlighting key findings and implications, of the following academic content:\n{text_excerpt}"
        
        current_conversation_history = []
        current_conversation_history.append({"role": "user", "content": user_prompt_for_ai})
        
        full_ai_response = await ask_ai(current_conversation_history)
        current_conversation_history.append({"role": "assistant", "content": full_ai_response})

        async with db_lock:
            db = load_db()
            db["conversation_history"][uid] = current_conversation_history
            save_db(db)

        for i in range(0, len(full_ai_response), 4000):
            await query.message.reply_text(full_ai_response[i:i+4000])

        translate_buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton("Translate to Spanish 🇪🇸", callback_data=f"translate_es_{fid}"),
             InlineKeyboardButton("Translate to French 🇫🇷", callback_data=f"translate_fr_{fid}")]
        ])
        await query.message.reply_text("Translate AI response:", reply_markup=translate_buttons)
        return

    # Handle Key Concepts extraction
    if action == "key_concepts":
        fid = value
        await query.answer("⏳ Extracting key concepts...")

        if not ai_allowed(uid):
            await query.message.reply_text("⚠️ Daily AI limit reached or AI disabled.")
            return
        ai_log(uid)

        async with db_lock:
            db = load_db()
            pdf_data = db["pdf_ai_cache"].get(fid)
            if not pdf_data:
                await query.message.reply_text("⚠️ PDF content unavailable for AI processing.")
                return
            text_excerpt = pdf_data["text_excerpt"]
        
        key_concepts_response = await extract_key_concepts(text_excerpt, uid=uid)

        # Update conversation history with the key concepts response
        current_conversation_history = db["conversation_history"].get(uid, [])
        current_conversation_history.append({"role": "user", "content": f"Extract key concepts from {pdf_data['name']}"})
        current_conversation_history.append({"role": "assistant", "content": key_concepts_response})
        async with db_lock:
            db["conversation_history"][uid] = current_conversation_history
            save_db(db)

        for i in range(0, len(key_concepts_response), 4000):
            await query.message.reply_text(key_concepts_response[i:i+4000])
        
        translate_buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton("Translate to Spanish 🇪🇸", callback_data=f"translate_es_{fid}"),
             InlineKeyboardButton("Translate to French 🇫🇷", callback_data=f"translate_fr_{fid}")]
        ])
        await query.message.reply_text("Translate AI response:", reply_markup=translate_buttons)
        return

    if action == "get_recommendations":
        current_fid = value
        await query.answer("⏳ Getting recommendations...")

        if not ai_allowed(uid):
            await query.message.reply_text("⚠️ Daily AI limit reached or AI disabled.")
            return
        ai_log(uid)
        
        recommended_fids = await get_recommendations(uid, current_fid)

        if not recommended_fids:
            await query.message.reply_text("No related documents found at this time.")
            return
        
        recommendations_message = "✨ Here are some related documents:\n"
        service = await asyncio.to_thread(get_drive_service)
        for fid in recommended_fids:
            try:
                file_metadata = await asyncio.to_thread(lambda: service.files().get(
                    fileId=fid,
                    fields="id,name,webViewLink"
                ).execute())
                recommendations_message += f"- <a href='{file_metadata.get('webViewLink')}'>{file_metadata.get('name')}</a> (ID: <code>{fid}</code>)\n"
            except Exception as e:
                print(f"Error fetching metadata for recommended file {fid}: {e}")
                recommendations_message += f"- Unknown File (ID: <code>{fid}</code>)\n"
        
        await query.message.reply_html(recommendations_message)
        return

    if action == "plagiarism_check":
        fid = value
        await query.answer("⏳ Performing plagiarism check...")

        if not ai_allowed(uid):
            await query.message.reply_text("⚠️ Daily AI limit reached or AI disabled.")
            return
        ai_log(uid)

        async with db_lock:
            db = load_db()
            pdf_data = db["pdf_ai_cache"].get(fid)
            if not pdf_data:
                await query.message.reply_text("⚠️ PDF content unavailable for plagiarism check.")
                return
            text_excerpt = pdf_data["text_excerpt"]
        
        plagiarism_report = await check_plagiarism(text_excerpt)

        current_conversation_history = db["conversation_history"].get(uid, [])
        current_conversation_history.append({"role": "user", "content": f"Perform plagiarism check on {pdf_data['name']}"})
        current_conversation_history.append({"role": "assistant", "content": plagiarism_report})
        async with db_lock:
            db["conversation_history"][uid] = current_conversation_history
            save_db(db)

        for i in range(0, len(plagiarism_report), 4000):
            await query.message.reply_text(plagiarism_report[i:i+4000])
        
        translate_buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton("Translate to Spanish 🇪🇸", callback_data=f"translate_es_{fid}"),
             InlineKeyboardButton("Translate to French 🇫🇷", callback_data=f"translate_fr_{fid}")]
        ])
        await query.message.reply_text("Translate AI response:", reply_markup=translate_buttons)
        return
        
    if action == "quiz":
        fid = value
        await query.answer("⏳ Generating quiz...")

        if not ai_allowed(uid):
            await query.message.reply_text("⚠️ Daily AI limit reached or AI disabled.")
            return
        ai_log(uid)
        
        async with db_lock:
            db = load_db()
            pdf_data = db["pdf_ai_cache"].get(fid)
            if not pdf_data:
                await query.message.reply_text("⚠️ PDF content unavailable for AI processing.")
                return
            text_excerpt = pdf_data["text_excerpt"]

        quiz_response = await generate_quiz(text_excerpt, uid=uid)

        current_conversation_history = db["conversation_history"].get(uid, [])
        current_conversation_history.append({"role": "user", "content": f"Generate a quiz from {pdf_data['name']}"})
        current_conversation_history.append({"role": "assistant", "content": quiz_response})
        async with db_lock:
            db["conversation_history"][uid] = current_conversation_history
            save_db(db)

        for i in range(0, len(quiz_response), 4000):
            await query.message.reply_text(quiz_response[i:i+4000])
        return

    # Handle explain action
    if action == "explain":
        fid = value
        await query.answer("⏳ Generating explanation...")

        if not ai_allowed(uid):
            await query.message.reply_text("⚠️ Daily AI limit reached or AI disabled.")
            return
        ai_log(uid)
        
        async with db_lock:
            db = load_db()
            pdf_data = db["pdf_ai_cache"].get(fid)
            if not pdf_data:
                await query.message.reply_text("⚠️ PDF content unavailable for AI processing.")
                return
            text_excerpt = pdf_data["text_excerpt"]

        user_prompt_for_ai = f"Explain clearly for a university student:\n{text_excerpt}"
        
        current_conversation_history = []
        current_conversation_history.append({"role": "user", "content": user_prompt_for_ai})
        
        full_ai_response = await ask_ai(current_conversation_history)
        current_conversation_history.append({"role": "assistant", "content": full_ai_response})

        async with db_lock:
            db = load_db()
            db["conversation_history"][uid] = current_conversation_history
            save_db(db)

        for i in range(0, len(full_ai_response), 4000):
            await query.message.reply_text(full_ai_response[i:i+4000])

        translate_buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton("Translate to Spanish 🇪🇸", callback=f"translate_es_{fid}"),
             InlineKeyboardButton("Translate to French 🇫🇷", callback_data=f"translate_fr_{fid}")]
        ])
        await query.message.reply_text("Translate AI response:", reply_markup=translate_buttons)
        return

    if action == "select_citation_style":
        fid_for_citation = value
        citation_style_buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton("APA", callback_data=f"cite_apa_{fid_for_citation})")],
            [InlineKeyboardButton("MLA", callback_data=f"cite_mla_{fid_for_citation})")]
        ])
        await query.message.reply_text("Choose citation style:", reply_markup=citation_style_buttons)
        return

    if action.startswith("cite_"):
        style = action.split("_")[1].upper() # APA, MLA
        fid = value
        await query.answer(f"⏳ Generating {style} citation...")

        if not ai_allowed(uid):
            await query.message.reply_text("⚠️ Daily AI limit reached or AI disabled.")
            return
        ai_log(uid)
        
        async with db_lock:
            db = load_db()
            pdf_data = db["pdf_ai_cache"].get(fid)
            if not pdf_data:
                await query.message.reply_text("⚠️ PDF content unavailable for AI processing.")
                return
            text_excerpt = pdf_data["text_excerpt"]
        
        citation_response = await generate_citation(text_excerpt, style)

        # Update conversation history with the citation response
        current_conversation_history = db["conversation_history"].get(uid, [])
        current_conversation_history.append({"role": "user", "content": f"Generate {style} citation for {pdf_data['name']}"})
        current_conversation_history.append({"role": "assistant", "content": citation_response})
        async with db_lock:
            db["conversation_history"][uid] = current_conversation_history
            save_db(db)

        for i in range(0, len(citation_response), 4000):
            await query.message.reply_text(citation_response[i:i+4000])
        
        translate_buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton("Translate to Spanish 🇪🇸", callback_data=f"translate_es_{fid}"),
             InlineKeyboardButton("Translate to French 🇫🇷", callback_data=f"translate_fr_{fid}")]
        ])
        await query.message.reply_text("Translate AI response:", reply_markup=translate_buttons)
        return
async def check_gemini_models(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return
    
    await update.message.reply_text("Checking available Gemini models...")
    models = await list_gemini_models()
    
    if models:
        model_list_str = "\n".join(models)
        await update.message.reply_html(f"<b>Available Gemini models for generateContent:</b>\n<pre>{model_list_str}</pre>")
    else:
        await update.message.reply_text("No Gemini models found that support generateContent, or an error occurred.")




async def feedback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Check if the message is from a group chat and if the bot is mentioned
    if update.effective_chat.type in ["group", "supergroup"] and not (context.bot.username in update.message.text if update.message else False):
        return
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return
    if not context.args:
        await update.message.reply_text("Please provide your feedback after the /feedback command. E.g., /feedback This bot is great!")
        return
    
    user_feedback = " ".join(context.args)
    user_info = update.effective_user
    
    feedback_message = (
        f"📢 New Feedback from @{user_info.username or user_info.id} (ID: {user_info.id}):\n"
        f"----------------------------------------\n"
        f"{user_feedback}"
    )
    
    if ADMIN_ID:
        try:
            await context.bot.send_message(chat_id=ADMIN_ID, text=feedback_message)
            async with db_lock:
                db = load_db()
                db["feedback_messages"].append(feedback_message)
                save_db(db)
            await update.message.reply_text("Thank you for your feedback! It has been sent to the admin.")
        except Exception as e:
            await update.message.reply_text(f"Sorry, I couldn't send your feedback. An error occurred: {e}")
    else:
        await update.message.reply_text("Feedback system is not configured. Please contact the bot owner directly.")

async def my_searches(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Check if the message is from a group chat and if the bot is mentioned
    if update.effective_chat.type in ["group", "supergroup"] and not (context.bot.username in update.message.text if update.message else False):
        return
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return
    async with db_lock:
        db = load_db()
        last_search_query = db["users"].get(uid, {}).get("last_search_query")
        
        if last_search_query:
            await update.message.reply_html(f"Your last search query was: <b>{last_search_query}</b>")
        else:
            await update.message.reply_text("You haven't performed any searches yet.")

async def last_read(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Check if the message is from a group chat and if the bot is mentioned
    if update.effective_chat.type in ["group", "supergroup"] and not (context.bot.username in update.message.text if update.message else False):
        return
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return
    async with db_lock:
        db = load_db()
        last_read_doc_id = db["users"].get(uid, {}).get("last_read_document")
        
        if last_read_doc_id:
            await update.message.reply_text("Retrieving your last read document...")
            service = await asyncio.to_thread(get_drive_service)
            try:
                # Fetch metadata for the file
                file_metadata = await asyncio.to_thread(lambda: service.files().get(
                    fileId=last_read_doc_id,
                    fields="id,name,mimeType,size,webViewLink,createdTime,modifiedTime",
                    supportsAllDrives=True
                ).execute())
                
                # Construct a list of files similar to search results
                files_to_send = [file_metadata]
                await send_files(update, context, files_to_send)
            except Exception as e:
                await update.message.reply_text(f"Could not retrieve the document. It might have been deleted or permissions changed. Error: {e}")
        else:
            await update.message.reply_text("You haven't accessed any documents yet to have a 'last read' one.")

async def broadcast_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text("Please provide the message to broadcast. E.g., /broadcast Hello everyone!")
        return

    message_to_send = " ".join(context.args)
    async with db_lock:
        db = load_db()
        user_ids = db["users"].keys()
        
        sent_count = 0
        failed_count = 0
        for uid in user_ids:
            try:
                await context.bot.send_message(chat_id=int(uid), text=message_to_send)
                sent_count += 1
            except Exception as e:
                # Log the error for failed sends
                print(f"Failed to send broadcast to user {uid}: {e}")
                failed_count += 1
        
        await update.message.reply_text(f"Broadcast sent to {sent_count} users. Failed to send to {failed_count} users.")

async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type in ["group", "supergroup"] and not (context.bot.username in update.message.text if update.message else False):
        return
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return
    async with db_lock:
        db = load_db()
        user_data = normalize_user(db, uid, update.effective_user.username or update.effective_user.first_name)
        
        today = str(date.today())
        ai_usage_today = db["ai_usage"].get(uid, {}).get(today, 0)
        ai_limit = AI_DAILY_LIMIT_PREMIUM if user_data.get("tier") == "premium" else AI_DAILY_LIMIT_FREE
        ai_remaining = max(0, ai_limit - ai_usage_today)
        user_persona = user_data.get("ai_persona", "default")

        msg = (
            f"👤 <b>Your Profile</b>\n"
            f"━━━━━━━━━━━━━━━━\n"
            f"🆔 User ID: <code>{uid}</code>\n"
            f"닉네임: @{user_data.get('username', 'N/A')}\n"
            f"✨ Tier: {user_data.get('tier', 'free').capitalize()}\n"
            f"🧠 AI Usage Today: {ai_usage_today}/{ai_limit} (Remaining: {ai_remaining})\n"
            f"🎭 AI Persona: {user_persona.capitalize()}\n"
        )
    await update.message.reply_html(msg)

async def set_persona(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return

    async with db_lock:
        db = load_db()
        user_data = normalize_user(db, uid)
    
    if user_data.get("tier") != "premium":
        await update.message.reply_text("🎭 AI persona customization is a premium feature.")
        return

    available_personas = ["default", "formal", "casual", "socratic"] # Define available personas
    
    if not context.args:
        current_persona = user_data.get("ai_persona", "default")
        await update.message.reply_html(
            f"🎭 Your current AI persona is: <b>{current_persona.capitalize()}</b>.\n"
            f"Choose from: {', '.join(available_personas)}.\n"
            f"Usage: /setpersona &lt;persona_name&gt;"
        )
        return
    
    new_persona = context.args[0].lower()
    if new_persona not in available_personas:
        await update.message.reply_text(f"Invalid persona. Available personas: {', '.join(available_personas)}.")
        return
    
    async with db_lock:
        db = load_db()
        db["users"][uid]["ai_persona"] = new_persona
        save_db(db)
    
    await update.message.reply_text(f"🎭 AI persona set to: {new_persona.capitalize()}.")

async def clear_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Check if the message is from a group chat and if the bot is mentioned
    if update.effective_chat.type in ["group", "supergroup"] and not (context.bot.username in update.message.text if update.message else False):
        return
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return
    async with db_lock:
        db = load_db()
        if uid in db["history"]:
            db["history"][uid] = []
            save_db(db)
            await update.message.reply_text("Your document history has been cleared.")
        else:
            await update.message.reply_text("You don't have any document history to clear.")

async def set_tier(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if len(context.args) != 2:
        await update.message.reply_text("Usage: /settier &lt;user_id&gt; &lt;tier&gt; (e.g., /settier 123456789 premium)")
        return
    
    target_uid = context.args[0]
    new_tier = context.args[1].lower()

    if new_tier not in ["free", "premium"]:
        await update.message.reply_text("Invalid tier. Available tiers: free, premium.")
        return

    async with db_lock:
        db = load_db()
        if target_uid in db["users"]:
            db["users"][target_uid]["tier"] = new_tier
            save_db(db)
            await update.message.reply_text(f"User {target_uid}'s tier has been set to {new_tier}.")
        else:
            await update.message.reply_text(f"User {target_uid} not found in database.")

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Check if the message is from a group chat and if the bot is mentioned
    if update.effective_chat.type in ["group", "supergroup"] and update.message and not (context.bot.username in update.message.text):
        return
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return
    
    user_help_text = (
        "<b>Available Commands:</b>\n"
        "/start - Welcome message and bot introduction\n"
        "/search &lt;query&gt; - Search for academic resources (just type your query directly)\n"
        "/history - View your recent document history\n"
        "/mysearches - View your last search query\n"
        "/lastread - Get your last read document\n"
        "/profile - View your user profile (tier, AI usage)\n"
        "/clearhistory - Clear your document history\n"
        "/feedback &lt;message&gt; - Send feedback to the bot administrator\n"
        "/help - Display this help message\n\n"
    )
    
    admin_help_text = (
        "<i>Admin commands:</i>\n"
        "/admin_dashboard - View bot statistics\n"
        "/check_gemini_models - List available Gemini models for AI content generation\n"
        "/broadcast &lt;message&gt; - Send a message to all bot users\n"
        "/settier &lt;user_id&gt; &lt;tier&gt; - Set a user's subscription tier\n"
        "/getuserinfo &lt;user_id&gt; - Get detailed info about a specific user\n"
        "/setwelcomemessage &lt;message&gt; - Set custom welcome message\n"
        "/blockuser &lt;user_id&gt; - Block a user by ID\n"
        "/unblockuser &lt;user_id&gt; - Unblock a user by ID\n"
        "/getfile &lt;file_id&gt; - Get file info by ID\n"
        "/addtag &lt;file_id&gt; &lt;tag&gt; - Add a tag to a file\n"
        "/cleanhistory &lt;days&gt; - Clean old history entries\n"
        "/listusers - List all registered users\n"
        "/listpopular - List most popular files\n"
        "/setaichunksize &lt;new_size&gt; - Set AI processing chunk size\n"
        "/sendfiletouser &lt;user_id&gt; &lt;file_id&gt; - Send a specific file to a user\n"
        "/listfeedback - Display recent feedback messages\n"
        "/backupdb - Backup the database\n"
        "/renamefile <file_id> <new_name> - Rename a file in Google Drive\n"
        "/deletefile <file_id> - Delete a file from Google Drive\n"
        "/build_index - Manually build/rebuild the document search index\n"
    )

    if update.effective_user.id == ADMIN_ID:
        await update.message.reply_html(user_help_text + admin_help_text)
    else:
        await update.message.reply_html(user_help_text)

async def get_user_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) > 1:
        await update.message.reply_text("Usage: /getuserinfo &lt;user_id&gt;")
        return
    
    target_uid = context.args[0]
    async with db_lock:
        db = load_db()
        user_data = db["users"].get(target_uid)

        if user_data:
            today = str(date.today())
            ai_usage_today = db["ai_usage"].get(target_uid, {}).get(today, 0)
            ai_limit = AI_DAILY_LIMIT_PREMIUM if user_data.get("tier") == "premium" else AI_DAILY_LIMIT_FREE
            ai_remaining = max(0, ai_limit - ai_usage_today)

            msg = (
                f"👤 <b>User Information for {target_uid}</b>\n"
                f"━━━━━━━━━━━━━━━━\n"
                f"🆔 User ID: <code>{target_uid}</code>\n"
                f"닉네임: @{user_data.get('username', 'N/A')}\n"
                f"✨ Tier: {user_data.get('tier', 'free').capitalize()}\n"
                f"⏰ Last Interaction: {user_data.get('last_interaction', 'N/A')}\n"
                f"🧠 AI Usage Today: {ai_usage_today}/{ai_limit} (Remaining: {ai_remaining})\n"
            )
            await update.message.reply_html(msg)
        else:
            await update.message.reply_text(f"User {target_uid} not found in database.")

async def admin_dashboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    async with db_lock:
        db = load_db()
        total_users = len(db.get("users", {}))
        premium_users = len([u for u in db.get("users", {}).values() if u.get("tier") == "premium"])
        total_downloads = db.get("downloads", 0)
        
        today = str(date.today())
        ai_usage_today = sum(u.get(today, 0) for u in db.get("ai_usage", {}).values())
        
        indexed_documents = len(db.get("document_index", {}))
        
        last_interaction_timestamps = [
            datetime.fromisoformat(u["last_interaction"])
            for u in db.get("users", {}).values()
            if "last_interaction" in u
        ]
        last_interaction = max(last_interaction_timestamps) if last_interaction_timestamps else "N/A"
        
        if isinstance(last_interaction, datetime):
            last_interaction_str = last_interaction.strftime("%Y-%m-%d %H:%M:%S")
        else:
            last_interaction_str = "N/A"

    msg = (
        f"📊 <b>Admin Dashboard</b>\n"
        f"━━━━━━━━━━━━━━━━\n"
        f"👥 <b>Users:</b>\n"
        f"   - Total: {total_users}\n"
        f"   - Premium: {premium_users}\n"
        f"📥 <b>Content:</b>\n"
        f"   - Total Downloads: {total_downloads}\n"
        f"   - Indexed Documents: {indexed_documents}\n"
        f"🧠 <b>AI Usage:</b>\n"
        f"   - Today's Queries: {ai_usage_today}\n"
        f"📈 <b>Activity:</b>\n"
        f"   - Last User Interaction: {last_interaction_str}\n"
    )
    await update.message.reply_html(msg)

async def set_welcome_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text("Please provide the custom welcome message. E.g., /setwelcomemessage Welcome to our bot!")
        return

    custom_message = " ".join(context.args)
    async with db_lock:
        db = load_db()
        db["custom_welcome_message"] = custom_message
        save_db(db)
    await update.message.reply_text("Custom welcome message has been set.")

async def block_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) > 1:
        await update.message.reply_text("Usage: /blockuser &lt;user_id&gt;")
        return
    
    target_uid = context.args[0]
    async with db_lock:
        db = load_db()
        if target_uid not in db["blocked_users"]:
            db["blocked_users"].append(target_uid)
            save_db(db)
            await update.message.reply_text(f"User {target_uid} has been blocked.")
        else:
            await update.message.reply_text(f"User {target_uid} is already blocked.")

async def unblock_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) > 1:
        await update.message.reply_text("Usage: /unblockuser &lt;user_id&gt;")
        return
    
    target_uid = context.args[0]
    async with db_lock:
        db = load_db()
        if target_uid in db["blocked_users"]:
            db["blocked_users"].remove(target_uid)
            save_db(db)
            await update.message.reply_text(f"User {target_uid} has been unblocked.")
        else:
            await update.message.reply_text(f"User {target_uid} is not blocked.")

async def get_file_info_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) > 1:
        await update.message.reply_text("Usage: /getfile &lt;file_id&gt;")
        return
    
    target_fid = context.args[0]
    service = await asyncio.to_thread(get_drive_service)
    try:
        file_metadata = await asyncio.to_thread(lambda: service.files().get(
            fileId=target_fid,
            fields="id,name,mimeType,size,webViewLink,createdTime,modifiedTime",
            supportsAllDrives=True
        ).execute())
        
        async with db_lock:
            db = load_db()
            download_count = db["file_downloads"].get(target_fid, 0)
            file_tags = db["file_tags"].get(target_fid, [])


        caption = (
            f"📄 <b>File Information for {file_metadata.get('name', 'N/A')}</b>\n"
            f"━━━━━━━━━━━━━━━━\n"
            f"🆔 File ID: <code>{file_metadata.get('id', 'N/A')}</code>\n"
            f"📝 Name: {file_metadata.get('name', 'N/A')}\n"
            f"📦 Size: {round(int(file_metadata.get('size',0))/1048576,2)} MB\n"
            f"🔗 Drive Link: <a href='{file_metadata.get('webViewLink', 'N/A')}'>View</a>\n"
            f"📅 Created: {file_metadata.get('createdTime', 'N/A')[:10]}\n"
            f"✍️ Modified: {file_metadata.get('modifiedTime', 'N/A')[:10]}\n"
            f"📥 Downloads: {download_count}\n"
            f"🏷️ Tags: {', '.join(file_tags) if file_tags else 'None'}\n"
        )
        await update.message.reply_html(caption)

    except Exception as e:
        await update.message.reply_text(f"Could not retrieve file information for ID {target_fid}. Error: {e}")

async def add_tag(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if len(context.args) != 2:
        await update.message.reply_text("Usage: /addtag &lt;file_id&gt; &lt;tag&gt;")
        return
    
    target_fid = context.args[0]
    tag = context.args[1]

    async with db_lock:
        db = load_db()
        db["file_tags"].setdefault(target_fid, []).append(tag)
        save_db(db)
    await update.message.reply_text(f"Tag '{tag}' added to file {target_fid}.")

async def clean_history_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) > 1 or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /cleanhistory &lt;days&gt; (e.g., /cleanhistory 90 to remove entries older than 90 days)")
        return
    
    days_to_keep = int(context.args[0])
    cutoff_date = datetime.now() - timedelta(days=days_to_keep)

    async with db_lock:
        db = load_db()
        cleaned_entries_count = 0
        for uid in db["history"]:
            initial_history_len = len(db["history"][uid])
            db["history"][uid] = [
                fid for fid in db["history"][uid] 
                if datetime.fromisoformat(db["users"].get(uid, {}).get("last_interaction", datetime.min.isoformat())) > cutoff_date # Assuming interaction time reflects usage
            ]
            cleaned_entries_count += (initial_history_len - len(db["history"][uid]))
        save_db(db)
    await update.message.reply_text(f"Cleaned {cleaned_entries_count} history entries older than {days_to_keep} days.")

async def list_users_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    async with db_lock:
        db = load_db()
        users_list = []
        for uid, user_data in db["users"].items():
            username = user_data.get("username", "N/A")
            tier = user_data.get("tier", "free")
            users_list.append(f"- ID: <code>{uid}</code> | Username: @{username} | Tier: {tier.capitalize()}")
        
        if users_list:
            message = "<b>Registered Users:</b>\n" + "\n".join(users_list)
        else:
            message = "No users registered yet."
        
        await update.message.reply_html(message)

async def list_popular_files_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return
    
    async with db_lock:
        db = load_db()
        popular_files = sorted(db["file_downloads"].items(), key=lambda item: item[1], reverse=True)
        
        message_parts = ["<b>Most Popular Files (Top 10):</b>"]
        if popular_files:
            for i, (fid, count) in enumerate(popular_files[:10]):
                file_name = db["pdf_ai_cache"].get(fid, {}).get("name", "Unknown File")
                message_parts.append(f"{i+1}. {file_name} (ID: <code>{fid}</code>) - Downloads: {count}")
        else:
            message_parts.append("No files downloaded yet.")
        
        await update.message.reply_html("\n".join(message_parts))

async def set_ai_chunk_size_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) > 1 or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /setaichunksize &lt;new_size&gt; (e.g., /setaichunksize 1500)")
        return
    
    new_size = int(context.args[0])
    if new_size <= 0:
        await update.message.reply_text("AI chunk size must be a positive integer.")
        return
    
    global AI_CHUNK_SIZE
    AI_CHUNK_SIZE = new_size
    await update.message.reply_text(f"AI_CHUNK_SIZE has been updated to {AI_CHUNK_SIZE}.")

async def list_feedback_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return
    
    async with db_lock:
        db = load_db()
        feedback_msgs = db.get("feedback_messages", [])

        if feedback_msgs:
            # Display last 5 feedback messages
            message = "<b>Recent Feedback Messages:</b>\n"
            for i, msg in enumerate(feedback_msgs[-5:]):
                message += f"\n--- Feedback {len(feedback_msgs) - 5 + i + 1} ---\n{msg}\n"
        else:
            message = "No feedback messages yet."
        
        await update.message.reply_html(message)


async def send_file_to_user_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if len(context.args) != 2:
        await update.message.reply_text("Usage: /sendfiletouser &lt;user_id&gt; &lt;file_id&gt;")
        return
    
    target_uid = context.args[0]
    target_fid = context.args[1]
    
    service = await asyncio.to_thread(get_drive_service)
    try:
        req = service.files().get_media(fileId=target_fid)
        fh = io.BytesIO()
        downloader = MediaIoBaseDownload(fh, req)
        done = False
        while not done:
            _, done = await asyncio.to_thread(downloader.next_chunk)
        fh.seek(0)

        file_metadata = await asyncio.to_thread(lambda: service.files().get(
            fileId=target_fid,
            fields="name"
        ).execute())
        file_name = file_metadata.get("name", "Unknown File")

        await context.bot.send_document(chat_id=int(target_uid), document=fh, filename=file_name, caption=f"📄 {file_name}")
        await update.message.reply_text(f"File '{file_name}' (ID: {target_fid}) sent to user {target_uid}.")
    except Exception as e:
        await update.message.reply_text(f"Failed to send file to user {target_uid}. Error: {e}")

async def backup_db():
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_filename = f"db_backup_{timestamp}.json"
    
    async with db_lock:
        try:
            with open("db.json", "r") as f_orig:
                data = f_orig.read()
            with open(backup_filename, "w") as f_backup:
                f_backup.write(data)
            print(f"Database backed up successfully to {backup_filename}.")
            return f"Database backed up successfully to `{backup_filename}`."
        except Exception as e:
            print(f"Failed to backup database. Error: {e}")
            return f"Failed to backup database. Error: {e}"

async def backup_db_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return
    
    message = await backup_db()
    await update.message.reply_text(message)

async def rename_file_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if len(context.args) < 2:
        await update.message.reply_text("Usage: /renamefile &lt;file_id&gt; &lt;new_name&gt;")
        return
    
    target_fid = context.args[0]
    new_name = " ".join(context.args[1:])

    service = await asyncio.to_thread(get_drive_service)
    try:
        file_metadata = {'name': new_name}
        updated_file = await asyncio.to_thread(lambda: service.files().update(
            fileId=target_fid,
            body=file_metadata,
            fields='name',
            supportsAllDrives=True
        ).execute())
        await update.message.reply_text(f"File '{target_fid}' renamed to '{updated_file.get('name')}'.")
    except Exception as e:
        await update.message.reply_text(f"Failed to rename file {target_fid}. Error: {e}")

async def delete_file_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) > 1:
        await update.message.reply_text("Usage: /deletefile &lt;file_id&gt;")
        return
    
    target_fid = context.args[0]
    service = await asyncio.to_thread(get_drive_service)
    try:
        await asyncio.to_thread(lambda: service.files().delete(fileId=target_fid, supportsAllDrives=True).execute())
        await update.message.reply_text(f"File '{target_fid}' deleted successfully.")
    except Exception as e:
        await update.message.reply_text(f"Failed to delete file {target_fid}. Error: {e}")

async def admin_build_index(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return
    
    await update.message.reply_text("Initiating document index build... This may take a while.")
    await build_document_index(context)
    await update.message.reply_text("Document index build process completed.")

async def set_file_permissions_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if len(context.args) != 3:
        await update.message.reply_text("Usage: /set_file_permissions &lt;file_id&gt; &lt;user_id&gt; &lt;role&gt;")
        return
    
    file_id = context.args[0]
    user_id = context.args[1]
    role = context.args[2].lower() # reader, writer, commenter

    if role not in ["reader", "writer", "commenter"]:
        await update.message.reply_text("Invalid role. Available roles: reader, writer, commenter.")
        return
    
    service = await asyncio.to_thread(get_drive_service)
    try:
        # In a real application, you would map the Telegram user_id to a Google email address.
        # For this implementation, we will use a placeholder email.
        # A more robust solution would involve users linking their Google accounts.
        target_email = f"{user_id}@placeholder.com" 

        # Create the permission
        new_permission = {
            'type': 'user',
            'role': role,
            'emailAddress': target_email
        }

        # First, try to find an existing permission for this user and file
        permissions_list = await asyncio.to_thread(lambda: service.permissions().list(
            fileId=file_id,
            fields='permissions(id,emailAddress)',
            supportsAllDrives=True
        ).execute())
        
        existing_permission_id = None
        for p in permissions_list.get('permissions', []):
            if p.get('emailAddress') == target_email:
                existing_permission_id = p['id']
                break

        if existing_permission_id:
            # If permission exists, delete and re-create to effectively update the role
            await asyncio.to_thread(lambda: service.permissions().delete(
                fileId=file_id,
                permissionId=existing_permission_id,
                supportsAllDrives=True
            ).execute())
            print(f"Deleted existing permission for {user_id} on {file_id}.")

        # Create new permission
        await asyncio.to_thread(lambda: service.permissions().create(
            fileId=file_id,
            body=new_permission,
            sendNotificationEmail=False,
            supportsAllDrives=True
        ).execute())
        
        await update.message.reply_text(f"Permissions for file {file_id} set to '{role}' for user {user_id} (email: {target_email}).")

    except Exception as e:
        await update.message.reply_text(f"Failed to set permissions for file {file_id}. Error: {e}")

async def revoke_file_permissions_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if len(context.args) != 2:
        await update.message.reply_text("Usage: /revoke_file_permissions &lt;file_id&gt; &lt;user_id&gt;")
        return
    
    file_id = context.args[0]
    user_id = context.args[1]

    service = await asyncio.to_thread(get_drive_service)
    try:
        target_email = f"{user_id}@placeholder.com" # Placeholder

        permissions_list = await asyncio.to_thread(lambda: service.permissions().list(
            fileId=file_id,
            fields='permissions(id,emailAddress)',
            supportsAllDrives=True
        ).execute())
        
        permission_id_to_delete = None
        for p in permissions_list.get('permissions', []):
            if p.get('emailAddress') == target_email:
                permission_id_to_delete = p['id']
                break

        if permission_id_to_delete:
            await asyncio.to_thread(lambda: service.permissions().delete(
                fileId=file_id,
                permissionId=permission_id_to_delete,
                supportsAllDrives=True
            ).execute())
            await update.message.reply_text(f"Permissions revoked for user {user_id} (email: {target_email}) on file {file_id}.")
        else:
            await update.message.reply_text(f"No explicit permission found for user {user_id} (email: {target_email}) on file {file_id}.")

    except Exception as e:
        await update.message.reply_text(f"Failed to revoke permissions for file {file_id}. Error: {e}")

async def shorten_link_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if len(context.args) != 1:
        await update.message.reply_text("Usage: /shorten_link &lt;file_id&gt;")
        return
    
    file_id = context.args[0]
    service = await asyncio.to_thread(get_drive_service)

    try:
        file_metadata = await asyncio.to_thread(lambda: service.files().get(
            fileId=file_id,
            fields="webViewLink,name",
            supportsAllDrives=True
        ).execute())
        
        long_link = file_metadata.get("webViewLink")
        file_name = file_metadata.get("name", "Unknown File")

        if not long_link:
            await update.message.reply_text(f"Could not retrieve webViewLink for file {file_id}.")
            return
        
        short_id = str(uuid4())[:8] # Generate a short, unique ID
        async with db_lock:
            db = load_db()
            db["short_links"][short_id] = {
                "file_id": file_id,
                "long_link": long_link,
                "created_at": datetime.now().isoformat(),
                "clicks": 0
            }
            save_db(db)
        
        bot_username = context.bot.username
        short_link = f"https://t.me/{bot_username}?start=shortlink_{short_id}"
        
        await update.message.reply_html(
            f"🔗 Shortened link for <b>{file_name}</b> (ID: <code>{file_id}</code>):\n"
            f"<a href='{short_link}'>{short_link}</a>\n\n"
            f"This link will redirect users to the original file in Google Drive."
        )

    except Exception as e:
        await update.message.reply_text(f"Failed to shorten link for file {file_id}. Error: {e}")

async def inline_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.inline_query.query
    if not query or len(query) < 3: # To avoid sending too many results on empty/short queries
        return

    uid = str(update.inline_query.from_user.id)
    files = await perform_search(query, uid)

    results = []
    for file in files:
        results.append(
            InlineQueryResultArticle(
                id=str(uuid4()),
                title=file['name'],
                description=f"Size: {round(int(file.get('size',0))/1048576,2)} MB",
                input_message_content=InputTextMessageContent(f"/inline_get {file['id']}")
            )
        )
    await update.inline_query.answer(results)

async def inline_get(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        return
    file_id = context.args[0]
    service = await asyncio.to_thread(get_drive_service)
    try:
        file_metadata = await asyncio.to_thread(lambda: service.files().get(
            fileId=file_id,
            fields="id,name,mimeType,size,webViewLink,createdTime,modifiedTime",
            supportsAllDrives=True
        ).execute())
        await send_files(update, context, [file_metadata])
    except Exception as e:
        await update.message.reply_text(f"Could not retrieve file with ID {file_id}. Error: {e}")

# ─── BOOT ───────────────────────────────────────────────────────────────────────
async def post_init(application: Application) -> None:
    user_commands = [
        ("start", "Start the bot and see welcome message"),
        ("history", "View your recent document history"),
        ("mysearches", "View your last search query"),
        ("lastread", "Get your last read document"),
        ("profile", "View your user profile"),
        ("setpersona", "Set your AI persona (Premium)"),
        ("clearhistory", "Clear your document history"),
        ("feedback", "Send feedback to the bot administrator"),
        ("help", "Display all available commands"),
    ]
    admin_commands = [
        ("admin_dashboard", "Access admin statistics"),
        ("broadcast", "Send a message to all users"),
        ("settier", "Set a user's subscription tier"),
        ("getuserinfo", "Get detailed info about a user"),
        ("setwelcomemessage", "Set custom welcome message"),
        ("blockuser", "Block a user by ID"),
        ("unblockuser", "Unblock a user by ID"),
        ("getfile", "Get file info by ID"),
        ("addtag", "Add a tag to a file"),
        ("cleanhistory", "Clean old history entries"),
        ("listusers", "List all registered users"),
        ("listpopular", "List most popular files"),
        ("setaichunksize", "Set AI processing chunk size"),
        ("sendfiletouser", "Send a specific file to a user"),
        ("listfeedback", "Display recent feedback messages"),
        ("backupdb", "Backup the database"),
        ("renamefile", "Rename a file in Google Drive"),
        ("deletefile", "Delete a file from Google Drive"),
        ("set_file_permissions", "Set permissions for a file"),
        ("revoke_file_permissions", "Revoke permissions for a file"),
        ("shorten_link", "Generate a shortened link for a file"),
    ]

    from telegram import BotCommandScopeAllPrivateChats, BotCommandScopeChat
    
    # Set user-facing commands for all private chats
    await application.bot.set_my_commands(user_commands, scope=BotCommandScopeAllPrivateChats())
    
    if ADMIN_ID:
        # For the admin, set all commands (user + admin commands) specifically for their chat
        combined_admin_commands = user_commands + admin_commands
        await application.bot.set_my_commands(combined_admin_commands, scope=BotCommandScopeChat(ADMIN_ID))

    # Build the document index at startup in the background
    asyncio.create_task(build_document_index())

async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = str(update.effective_user.id)
    if is_user_blocked(uid):
        return

    # Check if the message is from a group chat and if it's not a command
    if update.message.chat.type in ["group", "supergroup"] and update.message and not update.message.text.startswith('/'):
        # If in a group chat, only respond if bot is mentioned.
        if context.bot.username not in update.message.text:
            return # Ignore if not mentioned
    
    # Always treat non-command text as a search query
    await search_files(update, context)

if __name__ == "__main__":
    app = Application.builder().token(TOKEN).concurrent_updates(True).http_version("1.1").get_updates_http_version("1.1").post_init(post_init).read_timeout(30).write_timeout(30).connect_timeout(30).pool_timeout(30).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("check_gemini_models", check_gemini_models))
    app.add_handler(CommandHandler("admin_dashboard", admin_dashboard))
    app.add_handler(CommandHandler("feedback", feedback))
    app.add_handler(CommandHandler("mysearches", my_searches))
    app.add_handler(CommandHandler("lastread", last_read))
    app.add_handler(CommandHandler("broadcast", broadcast_message))
    app.add_handler(CommandHandler("profile", profile))
    app.add_handler(CommandHandler("setpersona", set_persona))
    app.add_handler(CommandHandler("clearhistory", clear_history))
    app.add_handler(CommandHandler("settier", set_tier))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("getuserinfo", get_user_info))
    app.add_handler(CommandHandler("setwelcomemessage", set_welcome_message))
    app.add_handler(CommandHandler("blockuser", block_user))
    app.add_handler(CommandHandler("unblockuser", unblock_user))
    app.add_handler(CommandHandler("getfile", get_file_info_admin))
    app.add_handler(CommandHandler("addtag", add_tag))
    app.add_handler(CommandHandler("cleanhistory", clean_history_admin))
    app.add_handler(CommandHandler("listusers", list_users_admin))
    app.add_handler(CommandHandler("listpopular", list_popular_files_admin))
    app.add_handler(CommandHandler("setaichunksize", set_ai_chunk_size_admin))
    app.add_handler(CommandHandler("sendfiletouser", send_file_to_user_admin))
    app.add_handler(CommandHandler("listfeedback", list_feedback_admin))
    app.add_handler(CommandHandler("backupdb", backup_db_command))
    app.add_handler(CommandHandler("renamefile", rename_file_admin))
    app.add_handler(CommandHandler("deletefile", delete_file_admin))
    app.add_handler(CommandHandler("build_index", admin_build_index))
    app.add_handler(CommandHandler("set_file_permissions", set_file_permissions_admin))
    app.add_handler(CommandHandler("revoke_file_permissions", revoke_file_permissions_admin))
    app.add_handler(CommandHandler("shorten_link", shorten_link_admin))
    app.add_handler(InlineQueryHandler(inline_search))
    app.add_handler(CommandHandler("inline_get", inline_get))
    app.add_handler(CommandHandler("history", history))
    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(MessageHandler(filters.Document.PDF, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message))

    print("🚀 KIRINYAGA UNIVERSE BOT — FULL AI & SEMANTIC SYSTEM ONLINE")
    app.run_polling()
