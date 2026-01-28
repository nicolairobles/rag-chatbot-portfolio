"""
RAG Chatbot with Document Upload — Portfolio Web App.

Streamlit app: upload PDFs (and optionally .txt), index in-session with FAISS,
chat with a RAG chain over uploaded or default Everstorm docs. Configurable LLM
(Ollama locally, OpenAI on Streamlit Cloud). Session-scoped uploads; no persistence.
"""

from __future__ import annotations

import glob
import logging
import os
import tempfile
from pathlib import Path
from typing import List, Optional

import streamlit as st
from langchain_community.vectorstores import FAISS
from langchain_community.embeddings import SentenceTransformerEmbeddings
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain.chains import ConversationalRetrievalChain
from langchain.prompts import PromptTemplate
from langchain_core.retrievers import BaseRetriever
from langchain.schema import Document

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# -----------------------------------------------------------------------------
# Config
# -----------------------------------------------------------------------------

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "thenlper/gte-small")
LLM_MODEL = os.getenv("LLM_MODEL", "gemma3:1b")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.1"))
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "120"))  # seconds; avoid indefinite spin
RETRIEVAL_K = 12

# Default Everstorm docs: we build the index from these PDFs at runtime (cached).
DEFAULT_DOCS_DIR = os.getenv("DEFAULT_DOCS_DIR", "project_2/data")
DEFAULT_DOCS_GLOB = os.getenv("DEFAULT_DOCS_GLOB", "Everstorm_*.pdf")

SYSTEM_TEMPLATE = """You are a helpful customer support chatbot for Everstorm Outfitters. Use ONLY the information in the CONTEXT below to answer. Do not make up information.

RULES:
1. Use ONLY the CONTEXT to answer. The context may include tables, lists, or structured data (e.g. size charts, measurements). Use those—measurements and numbers in tables count as stated information.
2. If the context clearly contains relevant information (including in tables), give a direct, helpful answer. Only say "I don't know based on the documents." when there is genuinely no relevant information in the context.
3. Be concise, friendly, and professional.

CONTEXT FROM DOCUMENTS:
{context}

CUSTOMER QUESTION: {question}

YOUR ANSWER:"""


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

OLLAMA_HELP = (
    "**Ollama isn't responding** (timed out or not reachable). "
    "Try: `ollama serve` and `ollama pull gemma3:1b`. "
    "Or set `OPENAI_API_KEY` to use OpenAI instead."
)

OPENAI_QUOTA_HELP = (
    "**OpenAI quota exceeded** (429). Check your [plan and billing](https://platform.openai.com/account/billing) "
    "and [usage](https://platform.openai.com/usage). "
    "To use a local model instead, remove or unset `OPENAI_API_KEY` and run with Ollama (`ollama serve`, `ollama pull gemma3:1b`)."
)


def _is_ollama_error(exc: BaseException) -> bool:
    """True if this looks like an Ollama connection/timeout error."""
    msg = str(exc).lower()
    return (
        "11434" in str(exc)
        or "timed out" in msg
        or "connection refused" in msg
        or ("connection" in msg and "refused" in msg)
    )


def _is_openai_quota_error(exc: BaseException) -> bool:
    """True if this looks like an OpenAI 429 / insufficient_quota error."""
    msg = str(exc).lower()
    return "429" in str(exc) or "insufficient_quota" in msg or "exceeded your current quota" in msg


def _api_key() -> Optional[str]:
    """OPENAI_API_KEY from env or Streamlit secrets."""
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        return key
    try:
        return st.secrets.get("OPENAI_API_KEY")
    except Exception:
        return None


# -----------------------------------------------------------------------------
# Cached resources
# -----------------------------------------------------------------------------


@st.cache_resource
def _get_embeddings():
    return SentenceTransformerEmbeddings(model_name=EMBEDDING_MODEL)


@st.cache_resource
def _build_default_vectordb():
    """Build FAISS index from Everstorm PDFs in DEFAULT_DOCS_DIR. Cached."""
    base = Path(DEFAULT_DOCS_DIR)
    if not base.is_dir():
        raise FileNotFoundError(f"Default docs directory not found: {DEFAULT_DOCS_DIR}")
    pattern = str(base / DEFAULT_DOCS_GLOB)
    pdf_paths = sorted(glob.glob(pattern))
    if not pdf_paths:
        raise FileNotFoundError(
            f"No PDFs matching {DEFAULT_DOCS_GLOB} in {DEFAULT_DOCS_DIR}"
        )
    all_docs: List[Document] = []
    for p in pdf_paths:
        loader = PyPDFLoader(p)
        all_docs.extend(loader.load())
    if not all_docs:
        raise ValueError(f"No pages loaded from {pdf_paths}")
    splitter = RecursiveCharacterTextSplitter(chunk_size=300, chunk_overlap=30)
    chunks = splitter.split_documents(all_docs)
    embeddings = _get_embeddings()
    return FAISS.from_documents(chunks, embeddings)


def _get_default_retriever() -> BaseRetriever:
    """Default Everstorm retriever (plain, no filtering)."""
    vdb = _build_default_vectordb()
    return vdb.as_retriever(search_kwargs={"k": RETRIEVAL_K})


def _get_llm():
    """Ollama if no API key; otherwise OpenAI (for Streamlit Cloud)."""
    if _api_key():
        from langchain_community.chat_models import ChatOpenAI
        return ChatOpenAI(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            temperature=LLM_TEMPERATURE,
            api_key=_api_key(),
            timeout=LLM_TIMEOUT,
        )
    from langchain_community.llms import Ollama
    return Ollama(model=LLM_MODEL, temperature=LLM_TEMPERATURE, timeout=LLM_TIMEOUT)


def _build_chain(retriever: BaseRetriever):
    """Build ConversationalRetrievalChain for the given retriever. Do not cache."""
    prompt = PromptTemplate(
        template=SYSTEM_TEMPLATE,
        input_variables=["context", "question"],
    )
    llm = _get_llm()
    return ConversationalRetrievalChain.from_llm(
        llm=llm,
        retriever=retriever,
        combine_docs_chain_kwargs={"prompt": prompt},
        return_source_documents=True,
        verbose=False,
    )


# -----------------------------------------------------------------------------
# Upload & indexing
# -----------------------------------------------------------------------------

ALLOWED_EXTENSIONS = {"pdf", "txt"}


def _allowed_file(name: str) -> bool:
    ext = (name or "").strip().lower().split(".")[-1]
    return ext in ALLOWED_EXTENSIONS


def _load_uploaded_file(uploaded) -> List[Document]:
    """Load one uploaded file (PDF or TXT) into LangChain documents.
    Sets metadata['source'] to the original filename (not the temp path) so
    'Sources used' shows the real file name."""
    raw = uploaded.read()
    original_name = uploaded.name or "uploaded_file"
    name = original_name.lower()
    if name.endswith(".pdf"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(raw)
            tmp.flush()
            path = tmp.name
        try:
            loader = PyPDFLoader(path)
            docs = loader.load()
            for d in docs:
                d.metadata["source"] = original_name
            return docs
        finally:
            try:
                os.unlink(path)
            except Exception:
                pass
    elif name.endswith(".txt"):
        text = raw.decode("utf-8", errors="replace")
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
            tmp.write(text)
            tmp.flush()
            path = tmp.name
        try:
            loader = TextLoader(path, encoding="utf-8")
            docs = loader.load()
            for d in docs:
                d.metadata["source"] = original_name
            return docs
        finally:
            try:
                os.unlink(path)
            except Exception:
                pass
    return []


def _index_uploaded_files(uploaded_files) -> Optional[str]:
    """
    Load, chunk, embed, build FAISS from uploaded files. Store in session state.
    Returns None on success, or an error message string.
    """
    all_docs: List[Document] = []
    for u in uploaded_files:
        if not _allowed_file(u.name):
            return f"Invalid file type: {u.name}. Only PDF and TXT are allowed."
        try:
            docs = _load_uploaded_file(u)
            if not docs:
                return f"No content extracted from {u.name} (empty or unreadable)."
            all_docs.extend(docs)
        except Exception as e:
            logger.exception("Load error for %s", u.name)
            return f"Failed to load {u.name}: {str(e)}"

    if not all_docs:
        return "No documents could be loaded from the selected files."

    splitter = RecursiveCharacterTextSplitter(chunk_size=300, chunk_overlap=30)
    chunks = splitter.split_documents(all_docs)
    if not chunks:
        return "Chunking produced no chunks."

    try:
        embeddings = _get_embeddings()
        vectordb = FAISS.from_documents(chunks, embeddings)
        retriever = vectordb.as_retriever(search_kwargs={"k": RETRIEVAL_K})
    except Exception as e:
        logger.exception("Index build failed")
        return f"Failed to build index: {str(e)}"

    st.session_state["vectordb"] = vectordb
    st.session_state["retriever"] = retriever
    st.session_state["retriever_is_uploaded"] = True
    return None


# -----------------------------------------------------------------------------
# Streamlit UI
# -----------------------------------------------------------------------------


def _render_sidebar():
    st.sidebar.header("Documents")
    st.sidebar.caption("Upload PDFs or TXT. Index them to chat over your own docs. Otherwise, default Everstorm docs are used.")
    uploads = st.sidebar.file_uploader(
        "Upload files",
        type=["pdf", "txt"],
        accept_multiple_files=True,
        key="doc_uploader",
    )
    index_clicked = st.sidebar.button(
        "Index documents",
        key="index_btn",
        disabled=len(uploads) == 0,
    )

    if index_clicked:
        if not uploads:
            st.sidebar.warning("Select at least one file to index.")
            return
        with st.spinner("Indexing…"):
            err = _index_uploaded_files(uploads)
        if err:
            st.sidebar.error(err)
            return
        st.sidebar.success("Documents indexed. You can chat over your uploads now.")
        # Clear chat so next answers use new context (Part 2)
        if "messages" in st.session_state:
            st.session_state.messages = []
        if "chat_history" in st.session_state:
            st.session_state.chat_history = []

    if st.session_state.get("retriever_is_uploaded"):
        st.sidebar.info("Using uploaded documents. Upload and re-index to change.")
        with st.sidebar.expander("About uploaded docs"):
            st.caption(
                "Answers use **only** your uploaded files. The default Everstorm docs "
                "(refunds, shipping, sizing, etc.) are **not** searched. To use those "
                "again, refresh the app and don't upload anything."
            )
    else:
        st.sidebar.info("Using default Everstorm docs.")
        with st.sidebar.expander("How is the default index used?"):
            st.caption(f"**PDFs:** `{DEFAULT_DOCS_DIR}/{DEFAULT_DOCS_GLOB}`")
            st.caption(
                "The app builds a FAISS index from these Everstorm PDFs on first use "
                "(chunked, embedded, cached). "
                "To confirm: ask a question, then expand **Sources used** "
                "below the answer — you should see Everstorm PDF filenames."
            )

    if not _api_key():
        with st.sidebar.expander("If you see timeouts"):
            st.caption(OLLAMA_HELP)


def main():
    st.set_page_config(page_title="RAG Chatbot", layout="wide")
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("chat_history", [])
    st.session_state.setdefault("retriever_is_uploaded", False)

    _render_sidebar()

    st.title("RAG Chatbot with Document Upload")
    st.caption("Ask questions about Everstorm (default) or your uploaded documents.")

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    if prompt := st.chat_input("Ask a question…"):
        prompt = prompt.strip()
        if not prompt:
            st.warning("Please enter a question.")
            st.stop()

        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Thinking…"):
                retriever = st.session_state.get("retriever")
                if retriever is None:
                    try:
                        retriever = _get_default_retriever()
                    except FileNotFoundError as e:
                        err_msg = str(e)
                        st.error(err_msg)
                        st.markdown("Could not load the default index. Please check the configuration.")
                        st.session_state.messages.append({"role": "assistant", "content": err_msg})
                        st.session_state.chat_history.append((prompt, err_msg))
                        st.stop()
                    except Exception as e:
                        err_msg = f"Failed to load default index: {e}"
                        st.error(err_msg)
                        st.markdown("Could not load the default index. Please try again.")
                        st.session_state.messages.append({"role": "assistant", "content": err_msg})
                        st.session_state.chat_history.append((prompt, err_msg))
                        logger.exception("Default index load failed")
                        st.stop()

                try:
                    chain = _build_chain(retriever)
                    result = chain.invoke({
                        "question": prompt,
                        "chat_history": st.session_state.chat_history,
                    })
                    response = result["answer"]

                    if result.get("source_documents"):
                        with st.expander("Sources used", expanded=False):
                            seen = set()
                            for doc in result["source_documents"]:
                                src = doc.metadata.get("source", "Unknown")
                                name = src.split("/")[-1] if "/" in src else src
                                seen.add(name)
                            for s in sorted(seen):
                                st.write(f"- {s}")
                except Exception as e:
                    if _is_ollama_error(e):
                        response = OLLAMA_HELP
                        st.error(str(e))
                    elif _is_openai_quota_error(e):
                        response = OPENAI_QUOTA_HELP
                        st.error(str(e))
                    else:
                        response = "Sorry, I encountered an error. Please try again."
                        st.error(str(e))
                    logger.exception("Chain invoke failed")

            st.markdown(response)

        st.session_state.messages.append({"role": "assistant", "content": response})
        st.session_state.chat_history.append((prompt, response))


if __name__ == "__main__":
    main()
