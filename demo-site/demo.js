"use strict";

const picker = document.querySelector("#scenario-picker");
const outcome = document.querySelector("#outcome");
const pair = document.querySelector("#pair");
const diff = document.querySelector("#review-inputs");
const files = document.querySelector("#changed-files");
const evidence = document.querySelector("#evidence");
const commits = document.querySelector("#evidence-commits");
const percentage = new Intl.NumberFormat("en", {
  style: "percent",
  maximumFractionDigits: 2,
});

function setText(id, value) {
  document.getElementById(id).textContent = value;
}

function pathItem(path) {
  const item = document.createElement("li");
  const code = document.createElement("code");
  code.textContent = path;
  item.append(code);
  return item;
}

function commitItem({ oid, subject }) {
  const item = pathItem(oid.slice(0, 12));
  item.firstElementChild.title = oid;
  const title = document.createElement("span");
  title.textContent = subject;
  item.append(title);
  return item;
}

function showScenario(scenario) {
  const { changed, status, suggestion } = scenario;
  const minimum = percentage.format(scenario.min_confidence);
  files.replaceChildren(...changed.map(pathItem));
  setText("settings", `${scenario.eligible_commits} eligible commits · ${minimum} minimum confidence`);
  diff.hidden = false;

  if (suggestion) {
    const confidence = percentage.format(suggestion.confidence);
    setText("companion-path", suggestion.path);
    setText("measure", `Historically changed with ${suggestion.trigger}.`);
    setText("joint-edits", `${suggestion.together}/${suggestion.trigger_commits}`);
    setText("confidence", confidence);
    setText("lift", `${suggestion.lift.toFixed(2)}×`);
    commits.replaceChildren(...scenario.evidence.map(commitItem));
    evidence.hidden = scenario.evidence.length === 0;
  }
  pair.hidden = !suggestion;

  outcome.dataset.status = status;
  switch (status) {
    case "recommended":
      outcome.textContent = "1 companion file found.";
      break;
    case "already_changed":
      outcome.textContent = "No companion suggestion. The test is already part of this change.";
      break;
    case "below_threshold":
      outcome.textContent = `No companion suggestion. The measured ${percentage.format(suggestion.confidence)} confidence falls below the ${minimum} minimum.`;
      break;
    default:
      outcome.textContent = "No companion suggestion for this change.";
  }
}

async function start() {
  outcome.textContent = "Loading the example…";
  try {
    const response = await fetch("./data.json");
    if (!response.ok) throw new Error("Unable to load the example");
    const data = await response.json();
    const selected = () => picker.querySelector("input:checked").value;
    showScenario(data.scenarios[selected()]);
    setText("fixture-version", ` · v${data.tool_version}`);
    picker.addEventListener("change", () => showScenario(data.scenarios[selected()]));
    picker.disabled = false;
  } catch {
    pair.hidden = true;
    diff.hidden = true;
    outcome.textContent = "The example could not load. Reload the page or try the CLI.";
  }
}

function enableCopy(buttonId, fieldId, statusId, messages) {
  const button = document.getElementById(buttonId);
  const field = document.getElementById(fieldId);
  const status = document.getElementById(statusId);
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(field.value);
      status.textContent = messages.copied;
    } catch {
      const details = field.closest("details");
      if (details) details.open = true;
      field.focus();
      field.select();
      status.textContent = messages.selected;
    }
  });
  button.hidden = false;
}

enableCopy("copy-command", "quick-start-command", "copy-status", {
  copied: "Command copied.",
  selected: "Command selected. Copy it and paste it into your terminal.",
});
enableCopy("copy-branch-command", "branch-review-command", "branch-copy-status", {
  copied: "PR review command copied.",
  selected: "PR review command selected. Copy it and paste it into your terminal.",
});
enableCopy("copy-workflow", "quick-start-workflow", "workflow-copy-status", {
  copied: "Workflow copied. Save it as .github/workflows/companion-files.yml.",
  selected: "Workflow selected. Copy it and save it as .github/workflows/companion-files.yml.",
});
enableCopy("copy-install-command", "install-workflow-command", "install-copy-status", {
  copied: "Install command copied.",
  selected: "Install command selected. Copy it and run it in your repository.",
});
enableCopy("copy-ci-step", "existing-ci-step", "ci-step-copy-status", {
  copied: "CI step copied. Paste it after checkout in your workflow.",
  selected: "CI step selected. Copy it and paste it after checkout in your workflow.",
});

start();
