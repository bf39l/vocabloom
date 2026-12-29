// Vocabloom frontend entry (M-G3 scaffold). Presentation only: every value shown
// comes from the bound Go services; provenance labels arrive pre-computed so the
// §11 rule lives in exactly one place (internal/uiapp/binding.go).

interface LookupView {
  result: Record<string, unknown> | null;
  provenance_label: string;
}

declare global {
  interface Window {
    go?: { main?: { App?: { Lookup(ctx: unknown, query: string): Promise<LookupView> } } };
  }
}

function render(view: LookupView | null, error: string | null): void {
  const root = document.getElementById("app");
  if (!root) return;
  root.textContent = "";
  const status = document.createElement("p");
  status.id = "status";
  if (error) {
    status.textContent = error;
  } else if (view) {
    status.textContent = view.provenance_label;
  } else {
    status.textContent = "Backend not connected — build with wails to enable lookups.";
  }
  root.appendChild(status);
}

async function lookup(query: string): Promise<void> {
  const app = window.go?.main?.App;
  if (!app) {
    render(null, null);
    return;
  }
  try {
    render(await app.Lookup(null, query), null);
  } catch (err) {
    render(null, String(err));
  }
}

const input = document.createElement("input");
input.id = "query";
input.placeholder = "Look up a word…";
input.addEventListener("keydown", (e) => {
  if ((e as KeyboardEvent).key === "Enter") void lookup(input.value);
});
document.getElementById("app")?.appendChild(input);
render(null, null);

export { lookup, render };
