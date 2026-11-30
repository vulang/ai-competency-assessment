"""
CV Analyzer service
===================
Stateless preprocessing of uploaded CVs: text extraction (with OCR fallback), normalization,
de-identification, sectioning and quality flags (thesis §2.4.3, §2.5).

The service stores nothing and never logs document content. The response keeps analysis data
(`document`) apart from replaced PII values (`vault`); callers must store the latter only in the
PII vault. Run with: uvicorn cv_analyzer.app.main:app --host 0.0.0.0 --port 8002
"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import JSONResponse

from ..preprocessing import (PREPROCESSING_VERSION, UnreadableDocument, UnsupportedFormat,
                             preprocess_bytes)
from ..preprocessing import ocr, pii

MAX_UPLOAD_BYTES = int(os.environ.get("CV_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
logger = logging.getLogger("cv_analyzer")


@asynccontextmanager
async def lifespan(_: FastAPI):
    pii._ner_tagger()  # load the NER model once instead of on the first upload
    if ocr.engine() is None:
        logger.warning("Tesseract with %s is unavailable; scanned pages will be flagged, not read.", ocr.LANGUAGES)
    yield


app = FastAPI(
    title="AI Competency CV Analyzer",
    description="Preprocessing and de-identification of CVs. Stateless; does not store or log documents.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health", tags=["Health"])
def health():
    return {"status": "ok", "service": "cv-analyzer", "preprocessing_version": PREPROCESSING_VERSION,
            "ocr_engine": ocr.engine()}


@app.post("/preprocess", tags=["Preprocessing"])
def preprocess(file: UploadFile = File(...)):
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return JSONResponse(status_code=413, content={"error": "file_too_large"})
    try:
        result = preprocess_bytes(data)
    except UnsupportedFormat as exc:
        return JSONResponse(status_code=415, content={"error": str(exc)})
    except UnreadableDocument as exc:
        return JSONResponse(status_code=422, content={"error": str(exc)})
    except Exception as exc:
        # Exception text may quote document content, so only the type is logged.
        logger.error("Preprocessing failed: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"error": "preprocessing_failed"})
    return {"document": result.document(), "vault": result.vault()}
