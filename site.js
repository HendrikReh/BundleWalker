document.querySelector(".choices").hidden = false;
const methods = document.querySelectorAll(".choices [data-method]");
const installs = document.querySelectorAll("code [data-method]");

for (const method of methods) {
  method.addEventListener("click", () => {
    for (const option of methods) {
      option.setAttribute("aria-pressed", String(option === method));
    }
    for (const install of installs) {
      install.hidden = install.dataset.method !== method.dataset.method;
    }
  });
}

const status = document.querySelector(".status");
let timeout;
for (const button of document.querySelectorAll(".copy")) {
  if (!navigator.clipboard?.writeText) break;
  button.hidden = false;
  const code = button.closest(".install, .terminal").querySelector("code");
  button.addEventListener("click", async () => {
    clearTimeout(timeout);
    try {
      await navigator.clipboard.writeText(code.innerText);
      status.textContent = "Copied to clipboard";
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(code);
      status.textContent = "Copy the selected text manually";
    }
    timeout = setTimeout(() => { status.textContent = ""; }, 2500);
  });
}
