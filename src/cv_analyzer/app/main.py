"""
CV Analyzer service
===================
Stateless preprocessing of uploaded CVs: text extraction (with OCR fallback), normalization,
de-identification, sectioning and quality flags (thesis §2.4.3, §2.5); LLM annotation of
de-identified CVs by two independent annotators (thesis §2.4.2, Phase 4); and competency inference
on de-identified CVs with a registered model bundle (thesis §2.15, Phase 8).

The service stores nothing and never logs document content. The response keeps analysis data
(`document`) apart from replaced PII values (`vault`); callers must store the latter only in the
PII vault. Run with: uvicorn cv_analyzer.app.main:app --host 0.0.0.0 --port 8002
"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..annotation import AnnotationError, annotate, load_profiles
from ..preprocessing import (PREPROCESSING_VERSION, UnreadableDocument, UnsupportedFormat,
                             preprocess_bytes)
from ..preprocessing import ocr, pii
from ..serving import BundleUnavailable, InferenceRefused, analyse, get_bundle
from ..serving.bundles import loaded_versions
from ..serving.inference import tier3_configured

MAX_UPLOAD_BYTES = int(os.environ.get("CV_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
logger = logging.getLogger("cv_analyzer")


@asynccontextmanager
async def lifespan(_: FastAPI):
    load_profiles()  # fail at start-up, not on the first request, when annotators are misconfigured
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
            "ocr_engine": ocr.engine(), "annotators": {k: p.public() for k, p in load_profiles().items()},
            "bundles": loaded_versions(), "tier3_configured": tier3_configured()}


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


class Indicator(BaseModel):
    code: str
    level: int = Field(ge=1, le=3)
    text_vi: str
    text_en: str


class RubricRule(BaseModel):
    level: int = Field(ge=0, le=3)
    accepted_evidence: str
    insufficient_evidence: str
    example: str


class Group(BaseModel):
    code: str
    name_vi: str
    name_en: str
    indicators: list[Indicator]
    rubric: list[RubricRule] = []


class Framework(BaseModel):
    version: str
    groups: list[Group] = Field(min_length=1)


class AnnotatedDocument(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)
    sections: list[dict] = []


class AnnotateRequest(BaseModel):
    annotator: str
    guideline_version: str
    framework: Framework
    document: AnnotatedDocument


_ANNOTATION_STATUS = {"pii_residue": 422, "llm_unavailable": 502, "llm_invalid_output": 502}


@app.post("/annotate", tags=["Annotation"])
def annotate_document(request: AnnotateRequest):
    """Label one de-identified CV with the named annotator. Text and replies are never logged."""
    profile = load_profiles().get(request.annotator)
    if profile is None:
        return JSONResponse(status_code=503, content={"error": "annotator_not_configured"})
    try:
        return annotate(request.document.model_dump(), request.framework.model_dump(), profile,
                        request.guideline_version)
    except AnnotationError as exc:
        return JSONResponse(status_code=_ANNOTATION_STATUS.get(exc.code, 500), content={"error": exc.code})
    except Exception as exc:
        logger.error("Annotation failed: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"error": "annotation_failed"})


class BundleReference(BaseModel):
    version: str = Field(max_length=64)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")


class AnalysedDocument(AnnotatedDocument):
    preprocessing_version: str


class AnalyzeRequest(BaseModel):
    bundle: BundleReference
    document: AnalysedDocument
    # False keeps the text local: Tier 3 is skipped and the fallback tiers answer.
    allow_llm: bool = True


@app.post("/analyze", tags=["Inference"])
def analyze_document(request: AnalyzeRequest):
    """Infer the seven-group profile of one de-identified CV. Text and replies are never logged."""
    try:
        loaded = get_bundle(request.bundle.version, request.bundle.sha256)
        return analyse(request.document.model_dump(), loaded, request.allow_llm)
    except BundleUnavailable as exc:
        logger.error("Bundle %s unavailable: %s", request.bundle.version, exc.code)
        return JSONResponse(status_code=503, content={"error": exc.code})
    except InferenceRefused as exc:
        return JSONResponse(status_code=422, content={"error": exc.code})
    except Exception as exc:
        logger.error("Analysis failed: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"error": "analysis_failed"})
