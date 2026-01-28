# RAG Chatbot with Document Upload

A **Retrieval-Augmented Generation (RAG)** chatbot you can use as a portfolio piece. Visitors can upload their own documents (PDFs and `.txt`), have them chunked and indexed in-session, and chat with a bot that uses **only** that uploaded context—or try it immediately with built-in Everstorm support docs if they don’t upload anything.

## Features

- **Document upload & in-session indexing**: Upload PDFs (and optionally `.txt`), click **Index documents**, then ask questions. The RAG chain uses only your uploaded docs.
- **Default docs**: If you haven’t uploaded anything this session, the app uses a pre-built Everstorm FAISS index (`project_2/faiss_index/`) so you can try it right away.
- **Configurable LLM**: Works locally with **Ollama** or on **Streamlit Community Cloud** with an API-backed LLM (e.g. OpenAI) via `OPENAI_API_KEY`.

## Local setup

1. **Clone and install**

   ```bash
   git clone <repo-url>
   cd rag-chatbot-portfolio
   pip install -r requirements.txt
   ```

2. **Optional — Ollama (local LLM)**

   - Install [Ollama](https://ollama.com), run `ollama serve`, and `ollama pull gemma3:1b`.
   - If Ollama is running and `OPENAI_API_KEY` is **not** set, the app uses Ollama.

3. **Run the app**

   ```bash
   streamlit run app.py
   ```

   Open the URL shown in the terminal. You can ask questions using the default Everstorm index, or upload PDFs/TXT, click **Index documents**, and chat over your uploads.

## Deploy on Streamlit Community Cloud

1. **Connect the repo**  
   [share.streamlit.io](https://share.streamlit.io) → **New app** → connect this GitHub repo → **main** branch → main file **`app.py`**.

2. **Secrets / env for the Cloud LLM**  
   Ollama does not run on Streamlit Cloud. Use an API-backed LLM (e.g. OpenAI):

   - In the app settings, add **Secrets** (e.g. `.streamlit/secrets.toml`) or **Environment variables**.
   - Set `OPENAI_API_KEY` to your OpenAI API key.

   The app uses OpenAI when `OPENAI_API_KEY` is set; otherwise it uses Ollama (local only).

3. **Deploy**  
   Save and deploy. The app will build and run. Use the public URL to chat with default docs or upload and index your own.

## Session-scoped uploads and default docs

- **Uploaded documents** are indexed **in-session only**. They are **not** stored on disk or in a database. Refreshing the page resets the session; you’d need to upload and index again.
- **Default docs**: The app builds a FAISS index from Everstorm PDFs in `project_2/data/` (e.g. `Everstorm_*.pdf`) on first use, then caches it. When no upload has been indexed in the current session, the app uses this default index.

## Configuration

| Env / secret      | Purpose |
|-------------------|--------|
| `OPENAI_API_KEY`  | Use OpenAI instead of Ollama (required for Cloud). Set via env or Streamlit secrets. |
| `OPENAI_MODEL`    | OpenAI model name (default: `gpt-4o-mini`). |
| `EMBEDDING_MODEL` | Sentence‑transformers model (default: `thenlper/gte-small`). |
| `DEFAULT_DOCS_DIR` | Directory containing Everstorm PDFs (default: `project_2/data`). |
| `DEFAULT_DOCS_GLOB`| Glob for default PDFs (default: `Everstorm_*.pdf`). |
| `LLM_MODEL`       | Ollama model (default: `gemma3:1b`). |
| `LLM_TEMPERATURE` | LLM temperature (default: `0.1`). |
| `LLM_TIMEOUT`     | LLM request timeout in seconds (default: `120`). Prevents indefinite spinning. |

## License

MIT.
