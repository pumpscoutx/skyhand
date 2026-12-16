// Turn the brain's command lines into words people read at a glance.
//   press #12 (button "Search")        -> Click “Search”
//   type #7 "Ada" (textbox "Name")     -> Type “Ada” into “Name”
//   goto "example.com"                 -> Open example.com

const KEY_NAMES = {
  cmd: "⌘", control: "Ctrl", ctrl: "Ctrl", option: "Alt", alt: "Alt", shift: "Shift", return: "Enter",
  escape: "Esc", delete: "Backspace", forwarddelete: "Delete", pageup: "Page Up", pagedown: "Page Down",
  left: "←", right: "→", up: "↑", down: "↓", space: "Space", tab: "Tab",
};

const q = (s) => `“${s}”`;
const clip = (s, n = 60) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

function quoted(s) {
  const m = s.match(/"((?:[^"\\]|\\.)*)"/);
  return m ? m[1].replace(/\\(.)/g, (_, c) => ("nrt".includes(c) ? " " : c)) : "";
}

function elementName(s) {
  // the "(role "name")" suffix describe_command adds
  const m = s.match(/\((\w+)(?: "((?:[^"\\]|\\.)*)")?\)\s*$/);
  return m ? { role: m[1], name: (m[2] || "").replace(/\\(.)/g, "$1") } : { role: "", name: "" };
}

function keys(combo) {
  return combo.split("+").map((k) => KEY_NAMES[k.toLowerCase()] || (k.length === 1 ? k.toUpperCase() : k[0].toUpperCase() + k.slice(1))).join(" + ");
}

export function describeStep(text, verb) {
  const s = String(text || "").trim();
  const word = (s.match(/^\w+/) || [""])[0].toLowerCase();
  const isElement = /^(press|click|type|focus) #\d+/.test(s);
  const el = isElement ? elementName(s) : null;
  const target = el && el.name ? q(clip(el.name, 40)) : el && el.role ? `the ${el.role}` : "";
  verb = verb || (isElement ? (word === "type" ? "el_type" : word === "focus" ? "el_focus" : "el_press") : word);

  switch (verb) {
    case "el_press":
      return { icon: "click", label: `Click ${target || "the element"}`, detail: "" };
    case "el_type": {
      const t = quoted(s.replace(/^type #\d+\s*/, ""));
      return { icon: "type", label: `Type ${q(clip(t, 32))}${target ? ` into ${target}` : ""}`, detail: t };
    }
    case "el_focus":
      return { icon: "click", label: `Focus ${target || "the field"}`, detail: "" };
    case "click": {
      const right = / right\b/.test(s);
      return { icon: "click", label: right ? "Right-click" : / x[23]\b/.test(s) ? "Click several times" : "Click", detail: "" };
    }
    case "double":
      return { icon: "click", label: "Double-click", detail: "" };
    case "move":
      return { icon: "pointer", label: "Point", detail: "" };
    case "drag":
      return { icon: "drag", label: "Drag", detail: "" };
    case "stroke":
      return { icon: "drag", label: "Draw", detail: "" };
    case "scroll": {
      const n = s.split(/\s+/).slice(1).map(Number);
      const dy = n[3] || 0, dx = n[2] || 0;
      const dir = Math.abs(dy) >= Math.abs(dx) ? (dy > 0 ? "down" : "up") : dx > 0 ? "right" : "left";
      return { icon: "scroll", label: `Scroll ${dir}`, detail: "" };
    }
    case "type": {
      const t = quoted(s);
      return { icon: "type", label: `Type ${q(clip(t, 40))}`, detail: t };
    }
    case "press":
      return { icon: "key", label: `Press ${keys(s.split(/\s+/)[1] || "")}`, detail: "" };
    case "hold":
      return { icon: "key", label: `Hold ${keys(s.split(/\s+/)[1] || "")}`, detail: "" };
    case "release":
      return { icon: "key", label: `Release ${keys(s.split(/\s+/)[1] || "")}`, detail: "" };
    case "wait": {
      const ms = Number(s.split(/\s+/)[1]) || 0;
      return { icon: "clock", label: `Wait ${ms >= 1000 ? (ms / 1000).toFixed(1) + " s" : ms + " ms"}`, detail: "" };
    }
    case "launch":
      return { icon: "pointer", label: `Open ${q(clip(quoted(s) || s.replace(/^\w+\s*/, ""), 40))}`, detail: "" };
    case "goto": {
      const t = quoted(s) || s.replace(/^\w+\s*/, "");
      if (["back", "forward", "reload"].includes(t)) return { icon: "globe", label: t === "reload" ? "Reload the page" : `Go ${t}`, detail: "" };
      const isUrl = !/\s/.test(t) && /\./.test(t);
      return { icon: "globe", label: isUrl ? `Open ${clip(t.replace(/^https?:\/\//, ""), 48)}` : `Search for ${q(clip(t, 40))}`, detail: t };
    }
    default:
      return { icon: "dot", label: clip(s, 70), detail: "" };
  }
}

export function duration(ms) {
  if (ms == null) return "";
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}
