// Progressive enhancement: press a key to click the button marked data-key="<key>",
// or focus the field marked data-focus-key="<key>". Pages work without this file.
document.addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  const target = event.target;
  const typing = target.matches?.("input, textarea, select");
  if (typing) {
    if (event.key === "Escape") target.blur();
    return;
  }
  const key = CSS.escape(event.key);
  const field = document.querySelector(`[data-focus-key="${key}"]`);
  if (field) {
    event.preventDefault();
    field.focus();
    return;
  }
  const button = document.querySelector(`[data-key="${key}"]`);
  if (button) {
    event.preventDefault();
    button.click();
  }
});
