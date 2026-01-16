# KIRINYAGA UNIVERSE BOT

This is a Telegram bot designed to help university students access academic resources from Google Drive, powered by AI for summarization and explanation.

## Features

*   Search for academic resources in Google Drive.
*   AI summarization and explanation of PDF content.
*   User history tracking.
*   Admin dashboard for monitoring and management.

## Setup and Installation

### 1. Prerequisites

*   Python 3.8+
*   `pip` (Python package installer)
*   **Tesseract OCR Engine:** Required for Multi-Modal AI features (extracting text from images within PDFs).
    *   **Windows:** Download and install from [Tesseract-OCR GitHub page](https://tesseract-ocr.github.io/tessdoc/Downloads.html). Make sure to add Tesseract to your system's PATH.
    *   **macOS:** `brew install tesseract` (using Homebrew)
    *   **Linux (Debian/Ubuntu):** `sudo apt update && sudo apt install tesseract-ocr`
*   **Poppler-utils:** Required by `pdf2image` for PDF rendering.
    *   **Linux (Debian/Ubuntu):** `sudo apt update && sudo apt install poppler-utils`

### 2. Google API Credentials

1.  Go to the [Google Cloud Console](https://console.cloud.google.com/).
2.  Create a new project or select an existing one.
3.  Enable the "Google Drive API".
4.  Go to "Credentials" and create an "OAuth client ID".
    *   Application type: Desktop app
    *   Download the `credentials.json` file and place it in the same directory as `bot.py`.
5.  The first time you run the bot, it will prompt you to authorize access to your Google Drive. This will create a `token.json` file, which stores your credentials for future use.

### 3. Telegram Bot Token

1.  Talk to BotFather on Telegram and create a new bot.
2.  Copy the HTTP API token.

### 4. Environment Variables

Create a `.env` file in the project root directory with the following variables:

```
BOT_TOKEN="YOUR_TELEGRAM_BOT_TOKEN"
FOLDER_ID="YOUR_GOOGLE_DRIVE_FOLDER_ID"
ADMIN_ID="YOUR_TELEGRAM_USER_ID" # Your Telegram user ID for admin commands
OPENAI_API_KEY="YOUR_OPENROUTER_API_KEY" # Or any OpenAI-compatible API key
```

### 5. Install Python Dependencies

```bash
pip install -r requirements.txt
```

### 6. Run the Bot

```bash
python bot.py
```

## Usage

*   Send `/start` to begin.
*   Send a search query to find academic resources.
*   Use `/help` for a list of commands.

## Contributing

Feel free to open issues or submit pull requests.
