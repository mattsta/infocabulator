// Notifications as eva toasts (M9.10), with an action button (Undo, Reload …).
// The server-rendered result banner (.flash) stays as the no-JS fallback: with this module
// it becomes a toast, and its Undo posts the same form.
import { showToast } from "/static/vendor/eva-ui/js/eva.js";

export function notify(message, { action, onAction, variant = "amber", duration = 8000 } = {}) {
  const { element: toast, dismiss } = showToast({ message, variant, duration });
  if (action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "eva-btn";
    button.dataset.size = "sm";
    button.textContent = action;
    button.addEventListener("click", () => { onAction?.(); dismiss(); });
    const close = toast.querySelector(".eva-toast-x");
    toast.insertBefore(button, close);
    toast.style.gridTemplateColumns = "1fr auto auto";
  }
  return toast;
}

const flash = document.querySelector(".flash[data-msg]");
if (flash) {
  const undo = flash.querySelector("form[action='/ui/undo']");
  notify(flash.dataset.msg, undo ? { action: "Undo", onAction: () => undo.requestSubmit(), duration: 30000 } : {});
  flash.hidden = true;
}
