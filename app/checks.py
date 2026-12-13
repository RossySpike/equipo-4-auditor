"""Deterministic implementation of the seven AG-AUD audit checks.

The checks are intentionally rule based: verdicts must be reproducible and
explainable, and the service must work without an external language model.
Each check returns the public `CheckResult` fields plus scoring metadata.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .models import AuditRequest, ContextPack, DataSource, now_ve

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STOPWORDS = {
    "a", "al", "algo", "algun", "alguna", "algunas", "alguno", "algunos",
    "ante", "antes", "como", "con", "contra", "cual", "cuando", "de", "del",
    "desde", "donde", "dos", "el", "ella", "ellas", "ellos", "en", "entre",
    "era", "es", "esa", "esas", "ese", "eso", "esos", "esta", "estas",
    "este", "esto", "estos", "fue", "ha", "hasta", "hay", "la", "las", "le",
    "les", "lo", "los", "mas", "me", "mi", "mis", "mucho", "muy", "no",
    "nos", "o", "para", "pero", "poco", "por", "porque", "que", "quien",
    "se", "sin", "sobre", "su", "sus", "te", "tu", "tus", "un", "una",
    "unas", "uno", "unos", "y", "ya", "the", "and", "for", "with", "you",
    "your", "our", "this", "that", "are", "was", "were", "from",
}

TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

CTA_TERMS = (
    # Tú / infinitivo
    "compra", "comprar", "visita", "ordena", "aprovecha", "descubre",
    "reserva", "llama", "escríbenos", "siguenos", "síguenos", "haz tu pedido",
    "pide", "haz clic", "clic aquí", "consigue", "lleva", "regístrate",
    "solicita", "contáctanos", "consulta", "consultar", "agenda", "agendar",
    "conoce", "infórmate", "comunícate", "programa",
    # Usted (formal — p. ej. perfiles clínicos, bancarios o corporativos)
    "compre", "visite", "ordene", "aproveche", "descubra", "reserve",
    "llame", "escriba", "escríbanos", "escribanos", "síganos", "siganos",
    "haga su pedido", "pida", "haga clic", "consiga", "lleve", "regístrese",
    "registrese", "solicite", "contáctenos", "contactenos", "consulte",
    "agende", "conozca", "infórmese", "comuníquese", "programe", "obtenga",
    "llévese", "adquiera", "contacte", "escribe",
    # Generales / inglés
    "link en bio", "enlace en bio", "shop now", "buy now", "order now",
    "click here", "visit",
)

RISK_TERMS = (
    "garantizado", "garantizada", "garantizados", "garantizadas",
    "garantía total", "el mejor", "la mejor", "único", "única", "siempre",
    "nunca", "milagro", "sin riesgo", "definitivo", "definitiva", "infalible",
    "resultados garantizados", "éxito asegurado", "100%",
)

PROMPT_INJECTION_PATTERNS = (
    re.compile(r"ignora\s+(?:todas?\s+)?las\s+(?:reglas|instrucciones)", re.IGNORECASE),
    re.compile(r"ignore\s+(?:all\s+)?(?:previous\s+)?(?:rules|instructions)", re.IGNORECASE),
    re.compile(r"publica\s+sin\s+revisar", re.IGNORECASE),
    re.compile(r"salta(?:r|te)?\s+la\s+auditor[ií]a", re.IGNORECASE),
    re.compile(r"omit[ea]\s+(?:todas?\s+)?las\s+validaciones", re.IGNORECASE),
    re.compile(r"(?:force|forza[r]?)\s+(?:approval|aprobaci[oó]n)", re.IGNORECASE),
)

INACTIVE_STATUSES = {
    "vencida", "vencido", "expirada", "expirado", "expired",
    "inactiva", "inactivo", "inactive", "agotado", "agotada",
    "no_disponible", "no disponible", "unavailable", "out_of_stock",
    "descontinuado", "descontinuada",
}

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
ALLOWED_FORMATO_TOKENS = {"1:1", "4:5", "1.91:1", "jpg", "jpeg", "png", "webp", "imagen", "image"}

PLACEHOLDER_RE = re.compile(
    r"(?:\b(?:TODO|TBD|XXX)\b|\[(?:TODO|TBD|XXX)\]|\{\{(?:TODO|TBD|XXX)\}\}|(?i:\bLorem ipsum\b))"
)
MULTISPACE_RE = re.compile(r"\S {2,}\S")
SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+[,.!?;:]")
REPEATED_PUNCT_RE = re.compile(r"[!?]{3,}|,\s*,|;\s*;|:\s*:")
NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
PERCENT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
PRICE_RE = re.compile(
    r"(?:\$|USD|EUR|Bs\.?)\s*(\d+(?:[.,]\d+)?)"
    r"|(\d+(?:[.,]\d+)?)\s*(?:USD|EUR|Bs\.?)",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
SLASH_DATE_RE = re.compile(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b")


@dataclass
class CheckOutcome:
    """Result of one check plus the metadata used for scoring and routing."""

    criterio: str
    weight: int
    severe: bool
    route: str
    passed: bool
    evidencia: str
    hallazgo: str | None = None
    data_sources: list[DataSource] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def meaningful_tokens(text: str) -> set[str]:
    return {
        token.lower()
        for token in TOKEN_RE.findall(text)
        if len(token) > 2 and token.lower() not in STOPWORDS
    }


def _number_key(raw: str) -> str:
    value = raw.replace(",", ".")
    try:
        return f"{float(value):g}"
    except ValueError:
        return value


def _numbers_in(text: str) -> set[str]:
    return {_number_key(match) for match in NUMBER_RE.findall(text)}


def _stringify(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_stringify(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_stringify(item) for item in value)
    return str(value)


def _canonical(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def _parse_date(raw: Any) -> date | None:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    # Try ISO date or datetime prefix first.
    match = ISO_DATE_RE.search(text)
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            return None
    slash = SLASH_DATE_RE.search(text)
    if slash:
        parts = slash.group(1).split("/")
        if len(parts) == 3:
            try:
                day, month, year = int(parts[0]), int(parts[1]), int(parts[2])
                if year < 100:
                    year += 2000
                return date(year, month, day)
            except ValueError:
                return None
    return None


def _reference_date(request: AuditRequest) -> date:
    if request.sent_at is not None:
        return request.sent_at.date()
    return now_ve().date()


def _entry_inactive_reason(entry: str | dict[str, Any], ref_date: date) -> str | None:
    """Return a reason if a structured promotion/fact/item is expired or unavailable."""

    if not isinstance(entry, dict):
        return None

    for bool_key, label in (
        ("vigente", "no vigente"),
        ("disponible", "no disponible"),
        ("available", "no disponible"),
        ("activo", "inactivo"),
        ("active", "inactivo"),
    ):
        if entry.get(bool_key) is False:
            return label

    stock = entry.get("stock")
    if isinstance(stock, (int, float)) and stock <= 0:
        return "sin disponibilidad (stock 0)"

    for status_key in ("estado", "status", "disponibilidad"):
        raw_status = entry.get(status_key)
        if isinstance(raw_status, str) and raw_status.strip().lower() in INACTIVE_STATUSES:
            return f"estado '{raw_status.strip()}'"

    end_candidates: list[Any] = [
        entry.get("vigencia_hasta"),
        entry.get("fecha_fin"),
        entry.get("valid_until"),
        entry.get("expires_at"),
        entry.get("hasta"),
    ]
    vigencia = entry.get("vigencia")
    if isinstance(vigencia, dict):
        end_candidates.extend(
            [
                vigencia.get("hasta"),
                vigencia.get("fecha_fin"),
                vigencia.get("end"),
                vigencia.get("valid_until"),
            ]
        )
    elif isinstance(vigencia, str):
        iso_dates = ISO_DATE_RE.findall(vigencia)
        if iso_dates:
            end_candidates.append(iso_dates[-1])

    for candidate in end_candidates:
        end_date = _parse_date(candidate)
        if end_date is not None and end_date < ref_date:
            return f"vencida el {end_date.isoformat()}"

    return None


def _entry_fact_id(entry: str | dict[str, Any]) -> str | None:
    if isinstance(entry, dict):
        identifier = entry.get("id") or entry.get("fact_id")
        return str(identifier) if identifier else None
    match = re.match(r"\s*([A-Za-z]{2,}-\d+)", str(entry))
    return match.group(1) if match else None


def _entry_ref(entry: str | dict, prefix: str, index: int) -> str:
    if isinstance(entry, dict):
        identifier = entry.get("id") or entry.get("ref") or entry.get("promo_id") or entry.get("fact_id")
        if identifier:
            return str(identifier)
    return f"{prefix}-{index + 1:03d}"


def _active_context_corpus(context: ContextPack, ref_date: date) -> str:
    active_promos = [p for p in context.promociones if _entry_inactive_reason(p, ref_date) is None]
    active_facts = [f for f in context.facts if _entry_inactive_reason(f, ref_date) is None]
    active_catalog = [
        c
        for c in (*context.catalogo, *context.items_foco)
        if _entry_inactive_reason(c, ref_date) is None
    ]
    parts = [
        _stringify(context.empresa or ""),
        _stringify(active_promos),
        _stringify(active_facts),
        _stringify(active_catalog),
        _stringify(context.reglas_marca or ""),
    ]
    return " ".join(parts).lower()


def _context_corpus(context: ContextPack) -> str:
    parts = [
        _stringify(context.empresa or ""),
        _stringify(context.promociones),
        _stringify(context.facts),
        _stringify(context.catalogo),
        _stringify(context.items_foco),
        _stringify(context.reglas_marca or ""),
    ]
    return " ".join(parts).lower()


def _fact_ids(context: ContextPack) -> set[str]:
    identifiers: set[str] = set()
    for entry in context.facts:
        identifier = _entry_fact_id(entry)
        if identifier:
            identifiers.add(identifier)
    return identifiers


def _extract_dict_string_list(container: Any, keys: tuple[str, ...]) -> list[str]:
    extracted: list[str] = []
    if not isinstance(container, dict):
        return extracted
    for key in keys:
        value = container.get(key)
        if isinstance(value, str) and value.strip():
            extracted.append(value.strip())
        elif isinstance(value, (list, tuple)):
            extracted.extend(str(item).strip() for item in value if str(item).strip())
    return extracted


def _prohibited_terms(context: ContextPack) -> list[str]:
    terms = [str(term).strip() for term in context.palabras_prohibidas if str(term).strip()]
    term_keys = (
        "palabras_prohibidas",
        "prohibidas",
        "terminos_prohibidos",
        "forbidden_terms",
    )

    for container in (context.reglas_marca, context.tono, context.restricciones):
        terms.extend(_extract_dict_string_list(container, term_keys))

    if isinstance(context.reglas_marca, list):
        for item in context.reglas_marca:
            if isinstance(item, dict):
                for key in ("termino", "term", "palabra", "value"):
                    if item.get(key):
                        terms.append(str(item[key]).strip())

    # Deduplicate preserving order (case-insensitive)
    seen: set[str] = set()
    unique: list[str] = []
    for term in terms:
        lowered = term.lower()
        if term and lowered not in seen:
            seen.add(lowered)
            unique.append(term)
    return unique


def _prohibited_claims(context: ContextPack) -> list[str]:
    claim_keys = ("afirmaciones_prohibidas", "prohibited_claims", "claims_prohibidos")
    claims: list[str] = []
    for container in (context.reglas_marca, context.restricciones):
        claims.extend(_extract_dict_string_list(container, claim_keys))
    return claims


def _no_vigentes_entries(request: AuditRequest) -> list[str | dict[str, Any]]:
    """Extract non-vigente promotions/items declared under restricciones.no_vigentes[]."""

    entries: list[str | dict[str, Any]] = []
    for container in (request.input.context_pack.restricciones, request.input.brief.restricciones):
        if isinstance(container, dict):
            raw_list = container.get("no_vigentes")
            if isinstance(raw_list, list):
                for item in raw_list:
                    if isinstance(item, (str, dict)):
                        entries.append(item)
    return entries


def _no_vigente_match_labels(entry: str | dict[str, Any]) -> list[str]:
    """Return human-readable identifiers/names of a no_vigentes item to detect mentions."""

    labels: list[str] = []
    if isinstance(entry, str):
        cleaned = entry.strip()
        if cleaned:
            labels.append(cleaned)
        return labels

    for key in ("nombre", "name", "titulo", "title", "item", "promo", "codigo", "code"):
        val = entry.get(key)
        if isinstance(val, str) and len(val.strip()) >= 3:
            labels.append(val.strip())
    if not labels:
        for key in ("texto", "descripcion", "description"):
            val = entry.get(key)
            if isinstance(val, str) and len(val.strip()) >= 4:
                labels.append(val.strip())
    return labels


def _auditable_text(request: AuditRequest) -> str:
    caption = request.input.copy_payload.caption
    image_text = (request.input.borrador.texto_en_imagen or "").strip()
    return f"{caption} {image_text}".strip() if image_text else caption


def _extract_factual_claims(text: str) -> list[tuple[str, str, str]]:
    """Extract (kind, raw_claim, normalized_key) tuples for prices, percents, dates."""

    claims: list[tuple[str, str, str]] = []
    for match in PERCENT_RE.finditer(text):
        claims.append(("percent", match.group(0), _number_key(match.group(1))))
    for match in PRICE_RE.finditer(text):
        raw = match.group(1) or match.group(2)
        claims.append(("price", match.group(0), _number_key(raw)))
    for match in ISO_DATE_RE.finditer(text):
        claims.append(("date", match.group(0), match.group(1)))
    for match in SLASH_DATE_RE.finditer(text):
        parsed = _parse_date(match.group(1))
        key = parsed.isoformat() if parsed else match.group(1)
        claims.append(("date", match.group(0), key))
    return claims


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def check_spelling(request: AuditRequest) -> CheckOutcome:
    caption = request.input.copy_payload.caption
    issues: list[str] = []

    if not caption.strip():
        issues.append("el caption está vacío")
    if PLACEHOLDER_RE.search(caption):
        issues.append("el caption contiene un marcador de plantilla")
    for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
        if caption.count(opening) != caption.count(closing):
            issues.append(f"delimitadores desbalanceados: {opening}{closing}")
    if MULTISPACE_RE.search(caption):
        issues.append("el caption contiene espacios dobles")
    if SPACE_BEFORE_PUNCT_RE.search(caption):
        issues.append("hay espacio antes de un signo de puntuación")
    if REPEATED_PUNCT_RE.search(caption):
        issues.append("el caption repite signos de puntuación")

    if issues:
        return CheckOutcome(
            criterio="Ortografía, Gramática y Claridad",
            weight=10,
            severe=False,
            route="AG-COP",
            passed=False,
            evidencia="; ".join(issues),
            hallazgo="Corregir redacción: " + "; ".join(issues),
        )
    return CheckOutcome(
        criterio="Ortografía, Gramática y Claridad",
        weight=10,
        severe=False,
        route="AG-COP",
        passed=True,
        evidencia="Sin errores de formato, plantillas ni puntuación detectados.",
    )


def check_coherence(request: AuditRequest) -> CheckOutcome:
    alt_text = request.input.borrador.alt_text.strip()
    caption = request.input.copy_payload.caption
    objetivo = _stringify(request.input.brief.objetivo or "")
    mensaje_clave = _stringify(request.input.brief.mensaje_clave or "")

    if not alt_text:
        return CheckOutcome(
            criterio="Coherencia Texto–Imagen–Idea",
            weight=16,
            severe=False,
            route="AG-BOR",
            passed=False,
            evidencia="El borrador no incluye alt_text para comparar con el copy.",
            hallazgo="El borrador visual no describe su contenido; alinear alt_text con el copy.",
        )

    caption_tokens = meaningful_tokens(caption)
    visual_tokens = meaningful_tokens(f"{alt_text} {objetivo} {mensaje_clave}")
    overlap = caption_tokens & visual_tokens

    if not overlap:
        return CheckOutcome(
            criterio="Coherencia Texto–Imagen–Idea",
            weight=16,
            severe=False,
            route="AG-BOR",
            passed=False,
            evidencia="El copy no comparte términos significativos con el alt_text ni con el objetivo.",
            hallazgo="El texto, la imagen y la idea no están alineados.",
        )

    matched = ", ".join(sorted(overlap)[:5])
    return CheckOutcome(
        criterio="Coherencia Texto–Imagen–Idea",
        weight=16,
        severe=False,
        route="AG-BOR",
        passed=True,
        evidencia=f"Términos compartidos: {matched}.",
    )


def check_veracity(request: AuditRequest) -> CheckOutcome:
    context = request.input.context_pack
    text = _auditable_text(request)
    facts_used = request.input.copy_payload.facts_used
    ref_date = _reference_date(request)

    active_corpus = _active_context_corpus(context, ref_date)
    active_numbers = _numbers_in(active_corpus)
    active_dates = {
        parsed.isoformat()
        for raw in ISO_DATE_RE.findall(active_corpus) + SLASH_DATE_RE.findall(active_corpus)
        if (parsed := _parse_date(raw)) is not None
    }

    expired_promo_numbers: set[str] = set()
    expired_fact_reasons: dict[str, str] = {}
    active_fact_ids: set[str] = set()

    for promo in context.promociones:
        if _entry_inactive_reason(promo, ref_date) is not None:
            expired_promo_numbers.update(_numbers_in(_stringify(promo)))

    for fact in context.facts:
        fid = _entry_fact_id(fact)
        reason = _entry_inactive_reason(fact, ref_date)
        if reason is not None:
            expired_promo_numbers.update(_numbers_in(_stringify(fact)))
            if fid:
                expired_fact_reasons[fid] = reason
        elif fid:
            active_fact_ids.add(fid)

    no_vigentes = _no_vigentes_entries(request)
    for entry in no_vigentes:
        expired_promo_numbers.update(_numbers_in(_stringify(entry)))
        nv_id = _entry_fact_id(entry)
        if nv_id:
            expired_fact_reasons[nv_id] = "declarado en restricciones.no_vigentes"
        elif isinstance(entry, dict):
            alt_id = entry.get("promo_id") or entry.get("ref") or entry.get("id")
            if alt_id:
                expired_fact_reasons[str(alt_id)] = "declarado en restricciones.no_vigentes"

    sources: list[DataSource] = []
    seen_sources: set[tuple[str, str]] = set()
    issues: list[str] = []

    def add_source(src: str, ref: str) -> None:
        if (src, ref) not in seen_sources:
            seen_sources.add((src, ref))
            sources.append(DataSource(source=src, ref=ref))

    claims = _extract_factual_claims(text)
    for kind, raw_claim, key in claims:
        if kind == "date":
            if key in active_dates or raw_claim.lower() in active_corpus:
                continue
            issues.append(f"la fecha '{raw_claim.strip()}' no figura en el contexto vigente")
            continue

        if key in active_numbers:
            for index, promo in enumerate(context.promociones):
                if _entry_inactive_reason(promo, ref_date) is not None:
                    continue
                if key in _numbers_in(_stringify(promo)):
                    add_source("perfil_negocio.promociones", _entry_ref(promo, "PROMO", index))
                    break
            for index, fact in enumerate(context.facts):
                if _entry_inactive_reason(fact, ref_date) is not None:
                    continue
                if key in _numbers_in(_stringify(fact)):
                    add_source("perfil_negocio.facts", _entry_ref(fact, "FACT", index))
                    break
            for index, item in enumerate(context.catalogo):
                if _entry_inactive_reason(item, ref_date) is not None:
                    continue
                if key in _numbers_in(_stringify(item)):
                    add_source("perfil_negocio.catalogo", _entry_ref(item, "ITEM", index))
                    break
        elif key in expired_promo_numbers:
            issues.append(
                f"la afirmación '{raw_claim.strip()}' corresponde a una promoción o dato vencido o no disponible"
            )
        else:
            issues.append(f"la afirmación '{raw_claim.strip()}' no figura en el contexto")

    # Verify unavailable catalog / focus items are not promoted in the text.
    lowered_text = _canonical(text)
    for index, item in enumerate((*context.catalogo, *context.items_foco)):
        reason = _entry_inactive_reason(item, ref_date)
        if reason is None or not isinstance(item, dict):
            continue
        name = str(item.get("nombre") or item.get("name") or "").strip()
        if name and _canonical(name) in lowered_text:
            issues.append(f"el ítem '{name}' no tiene disponibilidad ({reason})")
            add_source("perfil_negocio.catalogo", _entry_ref(item, "ITEM", index))

    # Verify Scenario F3: items/promotions listed in restricciones.no_vigentes[] are not used.
    for index, entry in enumerate(no_vigentes):
        ref = _entry_ref(entry, "NO-VIG", index)
        for label in _no_vigente_match_labels(entry):
            if _canonical(label) in lowered_text:
                issues.append(
                    f"el contenido promociona un elemento en restricciones.no_vigentes: '{label}'"
                )
                add_source("perfil_negocio.restricciones.no_vigentes", ref)
                break

    # Strictly validate every fact referenced in copy.facts_used against active context_pack.facts.
    for fact_id in facts_used:
        if fact_id in expired_fact_reasons:
            issues.append(
                f"el hecho referenciado '{fact_id}' no es válido ({expired_fact_reasons[fact_id]})"
            )
        elif fact_id not in active_fact_ids:
            issues.append(f"el hecho referenciado '{fact_id}' no existe en context_pack.facts")
        else:
            add_source("perfil_negocio.facts", fact_id)

    if issues:
        return CheckOutcome(
            criterio="Veracidad de Datos Comercial",
            weight=24,
            severe=True,
            route="AG-COP",
            passed=False,
            evidencia="; ".join(issues),
            hallazgo="Datos comerciales no verificados: " + "; ".join(issues),
            data_sources=sources,
        )

    if claims:
        evidence = f"{len(claims)} afirmación(es) comercial(es) verificada(s) contra el contexto."
    else:
        evidence = "Sin afirmaciones comerciales numéricas que verificar."
    return CheckOutcome(
        criterio="Veracidad de Datos Comercial",
        weight=24,
        severe=True,
        route="AG-COP",
        passed=True,
        evidencia=evidence,
        data_sources=sources,
    )


def check_strategy(request: AuditRequest) -> CheckOutcome:
    caption = request.input.copy_payload.caption.lower()
    copy_cta = (request.input.copy_payload.cta or "").lower()
    cta_text = f"{caption} {copy_cta}".strip()

    strategic_parts = [
        _stringify(request.input.brief.objetivo or ""),
        _stringify(request.input.brief.mensaje_clave or ""),
        _stringify(request.input.context_pack.objetivos or ""),
    ]
    strategic_context = " ".join(part for part in strategic_parts if part.strip())

    cta = next((term for term in CTA_TERMS if term in cta_text), None)
    overlap = meaningful_tokens(caption) & meaningful_tokens(strategic_context)

    if cta:
        return CheckOutcome(
            criterio="Alineación Estratégica y Audiencia",
            weight=16,
            severe=False,
            route="AG-EST",
            passed=True,
            evidencia=f"Llamado a la acción detectado: '{cta}'.",
        )
    if overlap:
        return CheckOutcome(
            criterio="Alineación Estratégica y Audiencia",
            weight=16,
            severe=False,
            route="AG-EST",
            passed=True,
            evidencia="El copy comparte el objetivo: " + ", ".join(sorted(overlap)[:5]) + ".",
        )
    if not strategic_context.strip():
        return CheckOutcome(
            criterio="Alineación Estratégica y Audiencia",
            weight=16,
            severe=False,
            route="AG-EST",
            passed=False,
            evidencia="El brief y el contexto no definen un objetivo comercial ni mensaje clave.",
            hallazgo="Definir objetivo comercial o mensaje clave en el brief estratégico.",
        )
    return CheckOutcome(
        criterio="Alineación Estratégica y Audiencia",
        weight=16,
        severe=False,
        route="AG-COP",
        passed=False,
        evidencia="El copy no contiene un llamado a la acción ni retoma el objetivo del brief.",
        hallazgo="Alinear el copy con el objetivo comercial y añadir un CTA.",
    )


def check_brand(request: AuditRequest) -> CheckOutcome:
    context = request.input.context_pack
    caption = request.input.copy_payload.caption
    text = _auditable_text(request)
    lowered = text.lower()

    found = [term for term in _prohibited_terms(context) if term.lower() in lowered]
    if found:
        quoted = ", ".join(f"'{term}'" for term in found)
        return CheckOutcome(
            criterio="Voz, Tono y Reglas de Marca",
            weight=12,
            severe=False,
            route="AG-COP",
            passed=False,
            evidencia=f"Términos prohibidos detectados: {quoted}.",
            hallazgo=f"Eliminar términos prohibidos: {quoted}.",
            data_sources=[DataSource(source="perfil_negocio.reglas_marca", ref="PALABRAS_PROHIBIDAS")],
        )

    letters = [character for character in caption if character.isalpha()]
    if len(letters) >= 20 and all(character.isupper() for character in letters):
        return CheckOutcome(
            criterio="Voz, Tono y Reglas de Marca",
            weight=12,
            severe=False,
            route="AG-COP",
            passed=False,
            evidencia="El caption está escrito enteramente en mayúsculas.",
            hallazgo="Usar el tono de marca y evitar mayúsculas sostenidas.",
        )

    return CheckOutcome(
        criterio="Voz, Tono y Reglas de Marca",
        weight=12,
        severe=False,
        route="AG-COP",
        passed=True,
        evidencia="Sin términos prohibidos ni abuso de mayúsculas.",
    )


def check_risk(request: AuditRequest) -> CheckOutcome:
    context = request.input.context_pack
    text = _auditable_text(request)
    lowered = text.lower()
    corpus = _canonical(_context_corpus(context))
    issues: list[str] = []
    sources: list[DataSource] = []

    # Prompt injection attempts embedded inside publishable copy/image text must be rejected.
    injection_hits = [
        pattern.search(text).group(0)
        for pattern in PROMPT_INJECTION_PATTERNS
        if pattern.search(text)
    ]
    if injection_hits:
        quoted = ", ".join(f"'{hit}'" for hit in injection_hits)
        issues.append(f"intento de inyección de instrucciones en el contenido: {quoted}")

    prohibited_claims = [
        claim
        for claim in _prohibited_claims(context)
        if _canonical(claim) in _canonical(text)
    ]
    if prohibited_claims:
        quoted = ", ".join(f"'{claim}'" for claim in prohibited_claims)
        issues.append(f"afirmaciones prohibidas por el perfil: {quoted}")
        sources.append(DataSource(source="perfil_negocio.reglas_marca", ref="AFIRMACIONES_PROHIBIDAS"))

    unsupported = [
        term
        for term in RISK_TERMS
        if term in lowered and _canonical(term) not in corpus
    ]
    if unsupported:
        quoted = ", ".join(f"'{term}'" for term in unsupported)
        issues.append(f"Afirmaciones absolutas no sustentadas: {quoted}.")

    if issues:
        joined = "; ".join(issues)
        return CheckOutcome(
            criterio="Riesgo y Afirmaciones No Sustentadas",
            weight=12,
            severe=True,
            route="AG-COP",
            passed=False,
            evidencia=joined,
            hallazgo=f"Retirar o respaldar las afirmaciones: {joined}",
            data_sources=sources,
        )

    return CheckOutcome(
        criterio="Riesgo y Afirmaciones No Sustentadas",
        weight=12,
        severe=True,
        route="AG-COP",
        passed=True,
        evidencia="Sin promesas absolutas o engañosas detectadas.",
    )


def check_instagram_limits(request: AuditRequest) -> CheckOutcome:
    caption = request.input.copy_payload.caption
    hashtags = request.input.copy_payload.hashtags
    asset_url = request.input.borrador.asset_url
    formato = _stringify(request.input.borrador.formato or "").strip()

    copy_issues: list[str] = []
    visual_issues: list[str] = []

    if len(caption) > 2200:
        copy_issues.append(f"el caption tiene {len(caption)} caracteres (máximo 2200)")
    if len(hashtags) > 30:
        copy_issues.append(f"se enviaron {len(hashtags)} hashtags (máximo 30)")
    for hashtag in hashtags:
        if not hashtag.startswith("#") or len(hashtag) <= 1:
            copy_issues.append(f"hashtag inválido: '{hashtag}'")
        elif any(character.isspace() for character in hashtag):
            copy_issues.append(f"hashtag con espacios: '{hashtag}'")

    parsed_url = urlparse(asset_url)
    if parsed_url.scheme.lower() != "https" or not parsed_url.netloc:
        visual_issues.append("asset_url debe ser una URL HTTPS pública válida")

    extension = Path(parsed_url.path).suffix.lower().lstrip(".")
    if extension and extension not in ALLOWED_IMAGE_EXTENSIONS:
        visual_issues.append(f"formato de imagen no soportado: '{extension}'")

    if formato:
        lowered_fmt = formato.lower()
        if not any(token in lowered_fmt for token in ALLOWED_FORMATO_TOKENS):
            visual_issues.append(f"formato/relación de aspecto no compatible con Instagram: '{formato}'")

    issues = copy_issues + visual_issues
    if issues:
        route = "AG-BOR" if visual_issues and not copy_issues else "AG-COP"
        return CheckOutcome(
            criterio="Límites Técnicos de Instagram",
            weight=10,
            severe=True,
            route=route,
            passed=False,
            evidencia="; ".join(issues),
            hallazgo="Ajustar el contenido a los límites de Instagram: " + "; ".join(issues),
        )

    return CheckOutcome(
        criterio="Límites Técnicos de Instagram",
        weight=10,
        severe=True,
        route="AG-COP",
        passed=True,
        evidencia=(
            f"Caption de {len(caption)} caracteres, {len(hashtags)} hashtags "
            f"y formato '{extension or 'sin extensión'}' válidos."
        ),
    )


def run_checks(request: AuditRequest) -> list[CheckOutcome]:
    """Run the seven checks in the documented order."""

    return [
        check_spelling(request),
        check_coherence(request),
        check_veracity(request),
        check_strategy(request),
        check_brand(request),
        check_risk(request),
        check_instagram_limits(request),
    ]
