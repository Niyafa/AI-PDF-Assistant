# AI-PDF-Assistant

AI PDF Assistant lets users upload PDFs and ask questions about their contents. It supports guest sessions, account-based chat history, secure sign-in, and a responsive interface powered by FastAPI and Google Gemini AI.

## Features

- Upload and analyze PDF documents
- Ask questions using Google Gemini
- Continue as a guest or create an account
- Save and review chat history for signed-in users
- Responsive HTML, CSS, and JavaScript frontend

## Prerequisites

- Python 3.12 or later
- A Google Gemini API key
- A modern web browser
- Optional: Visual Studio Code with the Live Server extension

## Installation

### 1. Clone the repository

```powershell
git clone https://github.com/Niyafa/AI-PDF-Assistant.git
cd AI-PDF-Assistant
```

### 2. Create and activate a virtual environment

```powershell
cd pdf-assistant\backend
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
```

If PowerShell prevents the virtual environment script from running:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.venv\Scripts\Activate.ps1
```

### 3. Install backend dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 4. Configure the environment

Create `pdf-assistant/backend/.env` and add:

```env
GOOGLE_API_KEY=your_google_gemini_api_key
AUTH_DATABASE_PATH=auth.sqlite3
```

You can copy the included example:

```powershell
Copy-Item .env.example .env
```

Create a Gemini API key in Google AI Studio, then replace `your_google_gemini_api_key` in `.env`.

## Run the application

### 1. Start the backend

From `pdf-assistant/backend`:

```powershell
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

The API will be available at `http://127.0.0.1:8000`. Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

### 2. Start the frontend

From `pdf-assistant/frontend`, start a local web server. With the VS Code Live Server extension:

1. Open `pdf-assistant/frontend/index.html`.
2. Click **Go Live** in the VS Code status bar.
3. Open `http://127.0.0.1:5500`.

Alternatively, use Python's built-in server:

```powershell
cd ..\frontend
py -m http.server 5500
```

Then open `http://127.0.0.1:5500/index.html`.

## Usage

1. Open the application in a browser.
2. Choose guest access or create an account.
3. Upload a PDF file.
4. Enter a question about the document.
5. Review the generated answer.

Signed-in users can access their saved chat history from the account interface.

## Project structure

```text
pdf-assistant/
  backend/
    main.py           # FastAPI application and authentication
    pdf_service.py    # Optional PDF processing helpers
    tests/            # Backend tests
  frontend/
    index.html        # Welcome screen
    home.html         # PDF upload and chat interface
    signin.html       # Sign-in page
    signup.html       # Account registration page
```

## Troubleshooting

- **CORS or connection error:** Confirm the backend is running on port `8000` and the frontend is served from `localhost:5500` or `127.0.0.1:5500`.
- **Gemini API error:** Confirm `GOOGLE_API_KEY` is set in `backend/.env` and that the key is valid.
- **Port already in use:** Stop the process using the port or change the port in both the `uvicorn` command and frontend API configuration.
- **Account database reset:** Delete `backend/auth.sqlite3` only when you intentionally want to remove local users and chat history.
