const identitySelect = document.getElementById("identity");
const sessionInput = document.getElementById("session");
const strictnessInput = document.getElementById("strictness");
const strictnessVal = document.getElementById("strictnessVal");
const queryInput = document.getElementById("query");
const submitBtn = document.getElementById("submitBtn");

strictnessInput.addEventListener("input", () => {
  strictnessVal.textContent = strictnessInput.value;
});

async function loadIdentities() {
  const res = await fetch("/api/identities");
  const identities = await res.json();
  identitySelect.innerHTML = identities
    .map((i) => `<option value="${i.id}">${i.name} — ${i.role} (${i.team})</option>`)
    .join("");
}

function badgeClass(decision) {
  return { permit: "permit", refuse: "refuse", transform: "transform", restrict: "restrict" }[decision] || "";
}

async function submitQuery() {
  submitBtn.disabled = true;
  submitBtn.textContent = "Running...";
  try {
    const payload = {
      identity_id: identitySelect.value,
      query: queryInput.value,
      session_id: sessionInput.value || "default",
      strictness: parseFloat(strictnessInput.value),
    };
    const res = await fetch("/api/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json();
      alert("Error: " + (err.detail || res.statusText));
      return;
    }
    const result = await res.json();
    renderResult(result);
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Submit query";
  }
}

function renderResult(result) {
  const badge = document.getElementById("decisionBadge");
  badge.innerHTML = `<span class="decision-badge ${badgeClass(result.decision)}">
    ${result.decision.toUpperCase()} ${result.transformation_type !== "none" ? "(" + result.transformation_type + ")" : ""}
  </span>`;
  document.getElementById("reasonText").textContent = result.reason;
  document.getElementById("policyRule").textContent = "Policy rule: " + result.policy_rule_invoked;
  document.getElementById("externalPayload").textContent = result.external_payload || "(nothing sent)";
  document.getElementById("externalResponse").textContent = result.external_response || "(no external response)";
  document.getElementById("finalAnswer").textContent = result.answer;

  fetch(`/api/audit/${result.query_id}`)
    .then((r) => r.json())
    .then((audit) => {
      document.getElementById("auditJson").textContent = JSON.stringify(audit, null, 2);
    });
}

submitBtn.addEventListener("click", submitQuery);
loadIdentities();
