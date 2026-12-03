(function () {
  "use strict";
  const { api } = window.RA;
  const form = document.getElementById("auth-form");
  const message = document.getElementById("form-message");
  const submit = document.getElementById("submit");
  const title = document.getElementById("form-title");
  const sub = document.getElementById("form-sub");
  const confirmField = document.getElementById("confirm-field");
  const hint = document.getElementById("password-hint");
  const tabs = document.querySelectorAll("[data-mode]");
  let mode = "login";
  let minLength = 8;

  const COPY = {
    login: { title: "Sign in", sub: "Your runs and files are private to your account.", button: "Sign in" },
    register: { title: "Create an account", sub: "New accounts are approved by an administrator before first sign-in.", button: "Create account" },
  };

  function setMode(next) {
    mode = next;
    const copy = COPY[next];
    title.textContent = copy.title;
    sub.textContent = copy.sub;
    submit.textContent = copy.button;
    confirmField.hidden = next !== "register";
    tabs.forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.mode === next)));
    document.getElementById("password").autocomplete = next === "register" ? "new-password" : "current-password";
    show("");
  }

  function show(text, kind) {
    message.textContent = text;
    message.dataset.kind = kind || "";
  }

  tabs.forEach((tab) => tab.addEventListener("click", () => setMode(tab.dataset.mode)));

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const email = form.email.value.trim();
    if (!email) return show("Enter your email address.", "error");
    submit.disabled = true;
    show("");
    try {
      if (mode === "login") {
        const out = await api("/api/auth/login", { json: { email, password: form.password.value }, quiet401: true });
        location.href = "/workspace" + (out && out.thread_id ? "#" + encodeURIComponent(out.thread_id) : "");
        return;
      }
      const out = await api("/api/auth/register", { json: { email, password: form.password.value, confirm: form.confirm.value } });
      show(out.message, "ok");
    } catch (error) {
      show(error.message, "error");
    } finally {
      submit.disabled = false;
    }
  });

  api("/api/config").then((config) => {
    minLength = config.password_min_length || minLength;
    hint.textContent = "At least " + minLength + " characters, with letters and numbers.";
  }).catch(() => {});
})();
