// Whether Forge's own shell has an operator session open in this tab. Forge sets it after its /auth/me
// succeeds and clears it when the operator is signed out; the Office shell reads it only to decide whether to
// offer a way back to Forge. It is a display hint, never a permission: Forge's screens check the operator token
// on the server, and an Office-only session never calls them. Kept apart from OfficeApp so Forge's main bundle
// can use it without loading the Office chunk.
const KEY = "forge.operator";

export function setOperatorHint(on: boolean) {
  try {
    if (on) sessionStorage.setItem(KEY, "1");
    else sessionStorage.removeItem(KEY);
  } catch {
    /* storage off: no hint, no link */
  }
}

export function hasOperatorHint(): boolean {
  try {
    return sessionStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}
