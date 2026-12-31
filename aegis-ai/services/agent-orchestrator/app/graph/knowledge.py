"""Curated defensive passages and Elasticsearch cosine retrieval."""
from dataclasses import dataclass
import json
import re

INDEX = "aegis-investigation-knowledge-v1"
CONCEPTS = {
    "authentication": ("authentication", "login", "sign in", "credential", "throttled", "rate limited"),
    "authorization": ("authorization", "denied", "permission", "access denied", "restricted", "role"),
    "traffic": ("traffic", "request summary", "request bursts", "volume", "rate limit", "availability"),
    "data_access": ("data access", "record count", "read summary", "bulk read", "export"),
    "evidence": ("evidence", "timeline", "provenance", "correlation"),
    "response": ("approval", "response", "containment", "review"),
}


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    passage: str
    concepts: tuple[str, ...]
    application_ids: tuple[str, ...] = ()
    incident_id: str | None = None

    def reference(self):
        return {"id": self.id, "title": self.title, "excerpt": self.passage,
                "kind": "laboratory_incident" if self.incident_id else "defensive_guidance",
                "incident_id": self.incident_id,
                "source": f"/api/v1/investigations/{self.incident_id}/report" if self.incident_id else
                          f"/api/v1/investigation-knowledge/{self.id}"}


GUIDANCE = {
    doc.id: doc for doc in (
        Document("auth-review-v1", "Review authentication anomalies",
                 "Compare throttled sign-ins with successful controls and the configured rate-limit policy. A throttle event records an outcome and does not establish account compromise.",
                 ("authentication", "evidence")),
        Document("access-review-v1", "Review authorization denials",
                 "Verify the denied operation against the application role policy. Separate denied requests from successful operations and preserve the original authorization outcome.",
                 ("authorization", "evidence")),
        Document("traffic-review-v1", "Review abnormal request volume",
                 "Compare request counts with a known traffic window and application baseline. A high request count alone does not identify cause or establish an outage.",
                 ("traffic", "evidence")),
        Document("data-review-v1", "Review unusual data reads",
                 "Compare record counts with the authorized operation and expected read volume. A count threshold alone does not establish transfer or disclosure of records.",
                 ("data_access", "evidence")),
        Document("response-review-v1", "Preserve evidence and obtain human approval",
                 "Preserve original event identifiers and timestamps. Review the policy and obtain human approval before consequential response. The laboratory records simulated results.",
                 ("evidence", "response")),
        Document("playbook-brute-force-v1", "Aegis brute-force response playbook",
                 "The brute_force_response playbook starts from reviewed authentication evidence. Review the evidence and wait for approval before any simulated containment or account action.",
                 ("authentication", "response")),
        Document("playbook-data-exfiltration-v1", "Aegis data-exfiltration response playbook",
                 "The data_exfiltration_response playbook is available when evidence and severity justify review. Record counts alone cannot establish a transfer. The lab requires approval before simulated containment.",
                 ("data_access", "response")),
        Document("verify-approval-v1", "Verify a simulated response decision",
                 "Confirm the incident and affected asset before review. Match the decision and outcome to the authenticated actor and the stored response audit.",
                 ("response", "evidence")),
        Document("shadow-disagreement-v1", "Review disagreement between Sigma and shadow scoring",
                 "Compare the rule match, model version and original application event. Treat missing counters and high model false-positive rates as reasons for analyst review.",
                 ("authentication", "authorization", "traffic", "data_access", "evidence", "response")),
        Document("report-lineage-v1", "Export an evidence-linked laboratory report",
                 "Include original event IDs, timestamps, retrieved document IDs and the simulated response status. Mark unverified intent and impact as uncertain.",
                 ("evidence",)),
    )
}


def embedding(text: str) -> list[float]:
    """Map telemetry terms and defensive synonyms into fixed concept dimensions."""
    words = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()).strip() + " "
    return [float(any(f" {term} " in words for term in synonyms)) for synonyms in CONCEPTS.values()]


def retrieve_request(documents, vector, applications, size):
    return {
        "size": size,
        "_source": False,
        "min_score": 1.15,
        "query": {"script_score": {
            "query": {"bool": {"filter": [
                {"terms": {"_id": list(documents)}},
                {"terms": {"scope": ["shared", *applications]}},
            ]}},
            "script": {"source": "cosineSimilarity(params.vector, 'embedding') + 1.0",
                       "params": {"vector": vector}},
        }},
    }


async def retrieve(client, origin, text, applications, history):
    vector = embedding(text)
    if not any(vector):
        return []
    documents = {**GUIDANCE, **{item.id: item for item in history if set(item.application_ids) & set(applications)}}
    url = f"{origin.rstrip('/')}/{INDEX}"
    mapping = {"mappings": {"dynamic": "strict", "properties": {
        "embedding": {"type": "dense_vector", "dims": len(CONCEPTS), "index": False},
        "scope": {"type": "keyword"},
    }}}
    if (await client.head(url)).status_code == 404:
        created = await client.put(url, json=mapping)
        error = created.json().get("error", {})
        if not created.is_success and (not isinstance(error, dict) or error.get("type") != "resource_already_exists_exception"):
            created.raise_for_status()

    lines = []
    for doc in documents.values():
        lines.append(json.dumps({"index": {"_id": doc.id}}))
        lines.append(json.dumps({"scope": list(doc.application_ids) or ["shared"],
                                 "embedding": [float(key in doc.concepts) for key in CONCEPTS]}))
    indexed = await client.post(f"{url}/_bulk", content="\n".join(lines) + "\n", params={"refresh": "true"},
                                headers={"Content-Type": "application/x-ndjson"})
    indexed.raise_for_status()
    if indexed.json().get("errors"):
        raise ValueError("Knowledge vector indexing failed")
    results = []
    prior = {key: doc for key, doc in documents.items() if doc.incident_id}
    for scope, limit in ((GUIDANCE, 2 if prior else 3), (prior, 1)):
        if not scope:
            continue
        response = await client.post(f"{url}/_search", json=retrieve_request(scope, vector, applications, limit))
        response.raise_for_status()
        for hit in response.json()["hits"]["hits"][:limit]:
            doc = scope.get(hit.get("_id"))
            if doc and isinstance(hit.get("_score"), (float, int)) and 1.15 <= hit["_score"] <= 2.0001:
                results.append({**doc.reference(), "similarity": round(hit["_score"] - 1, 4)})
    return results
