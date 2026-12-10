export type ButtonGroup =
  | "Disabled"
  | "Gamepad"
  | "D-pad"
  | "Sticks"
  | "Mouse"
  | "Media"
  | "Keyboard"
  | "Other";

const GROUP_ORDER: ButtonGroup[] = [
  "Disabled",
  "Gamepad",
  "D-pad",
  "Sticks",
  "Mouse",
  "Media",
  "Keyboard",
  "Other",
];

const EXACT: Record<string, [ButtonGroup, string]> = {
  DISABLED: ["Disabled", "Disabled"],

  BTN_SOUTH: ["Gamepad", "A"],
  BTN_EAST: ["Gamepad", "B"],
  BTN_NORTH: ["Gamepad", "Y"],
  BTN_WEST: ["Gamepad", "X"],
  BTN_TL: ["Gamepad", "LB"],
  BTN_TR: ["Gamepad", "RB"],
  BTN_TL2: ["Gamepad", "LT"],
  BTN_TR2: ["Gamepad", "RT"],
  BTN_THUMBL: ["Gamepad", "L3"],
  BTN_THUMBR: ["Gamepad", "R3"],
  BTN_SELECT: ["Gamepad", "View"],
  BTN_START: ["Gamepad", "Menu"],
  BTN_MODE: ["Gamepad", "Guide"],

  BTN_LEFT: ["Mouse", "Left click"],
  BTN_MIDDLE: ["Mouse", "Middle click"],
  BTN_RIGHT: ["Mouse", "Right click"],
  BTN_SIDE: ["Mouse", "Mouse side"],
  BTN_EXTRA: ["Mouse", "Mouse extra"],
};

const KEY_OVERRIDES: Record<string, string> = {
  ESC: "Esc",
  LEFTBRACE: "[",
  RIGHTBRACE: "]",
  SEMICOLON: ";",
  APOSTROPHE: "'",
  GRAVE: "`",
  BACKSLASH: "\\",
  COMMA: ",",
  DOT: ".",
  SLASH: "/",
  MINUS: "-",
  EQUAL: "=",
  SPACE: "Space",
  ENTER: "Enter",
  TAB: "Tab",
  BACKSPACE: "Backspace",
  CAPSLOCK: "Caps Lock",
  NUMLOCK: "Num Lock",
  SCROLLLOCK: "Scroll Lock",
  LEFTSHIFT: "Left Shift",
  RIGHTSHIFT: "Right Shift",
  LEFTCTRL: "Left Ctrl",
  RIGHTCTRL: "Right Ctrl",
  LEFTALT: "Left Alt",
  RIGHTALT: "Right Alt",
  LEFTMETA: "Left Super",
  RIGHTMETA: "Right Super",
  PAGEUP: "Page Up",
  PAGEDOWN: "Page Down",
  PRINT: "Print Screen",
  SYSRQ: "SysRq",
  PAUSE: "Pause",
  INSERT: "Insert",
  DELETE: "Delete",
  HOME: "Home",
  END: "End",
  UP: "Up",
  DOWN: "Down",
  LEFT: "Left",
  RIGHT: "Right",
};

const MEDIA_OVERRIDES: Record<string, string> = {
  PLAY: "Play",
  PAUSE: "Pause",
  PLAYPAUSE: "Play / Pause",
  STOP: "Stop",
  NEXT: "Next track",
  NEXTSONG: "Next track",
  PREV: "Previous track",
  PREVIOUS: "Previous track",
  PREVIOUSSONG: "Previous track",
  VOL_UP: "Volume up",
  VOLUMEUP: "Volume up",
  VOLUP: "Volume up",
  VOL_DOWN: "Volume down",
  VOLUMEDOWN: "Volume down",
  VOLDOWN: "Volume down",
  MUTE: "Mute",
  RECORD: "Record",
  REWIND: "Rewind",
  FASTFORWARD: "Fast forward",
};

function formatWords(raw: string): string {
  return raw
    .split("_")
    .filter(Boolean)
    .map((w) => (/^(F\d+|\d+|[A-Z])$/.test(w) ? w : w[0].toUpperCase() + w.slice(1).toLowerCase()))
    .join(" ");
}

function axisDirection(suffix: string, negLabel: string, posLabel: string): string | null {
  if (suffix === "NEG" || suffix === "MIN" || suffix === "LEFT" || suffix === "UP") return negLabel;
  if (suffix === "POS" || suffix === "MAX" || suffix === "RIGHT" || suffix === "DOWN") return posLabel;
  return null;
}

function classify(code: string): [ButtonGroup, string] {
  const exact = EXACT[code];
  if (exact) return exact;

  if (code.startsWith("ABS_HAT0")) {
    const rest = code.slice("ABS_HAT0".length).replace(/^_/, "");
    if (rest.startsWith("X_")) {
      const dir = axisDirection(rest.slice(2), "D-pad left", "D-pad right");
      if (dir) return ["D-pad", dir];
    }
    if (rest.startsWith("Y_")) {
      const dir = axisDirection(rest.slice(2), "D-pad up", "D-pad down");
      if (dir) return ["D-pad", dir];
    }
    const direct = axisDirection(rest, "", "");
    if (direct !== null) {
      return ["D-pad", `D-pad ${rest.toLowerCase()}`];
    }
    return ["D-pad", `D-pad ${formatWords(rest)}`];
  }

  const stickAxes: [string, string, string, string][] = [
    ["ABS_X_", "Left stick left", "Left stick right", "Left stick"],
    ["ABS_Y_", "Left stick up", "Left stick down", "Left stick"],
    ["ABS_RX_", "Right stick left", "Right stick right", "Right stick"],
    ["ABS_RY_", "Right stick up", "Right stick down", "Right stick"],
  ];
  for (const [prefix, neg, pos, label] of stickAxes) {
    if (code.startsWith(prefix)) {
      const suffix = code.slice(prefix.length);
      return ["Sticks", axisDirection(suffix, neg, pos) ?? `${label} ${formatWords(suffix)}`];
    }
  }

  if (code.startsWith("REL_WHEEL_")) {
    const suffix = code.slice("REL_WHEEL_".length);
    return ["Mouse", axisDirection(suffix, "Scroll down", "Scroll up") ?? `Scroll ${formatWords(suffix)}`];
  }
  if (code.startsWith("REL_HWHEEL_")) {
    const suffix = code.slice("REL_HWHEEL_".length);
    return ["Mouse", axisDirection(suffix, "Scroll left", "Scroll right") ?? `H-scroll ${formatWords(suffix)}`];
  }

  if (code.startsWith("MD_")) {
    const rest = code.slice(3);
    return ["Media", MEDIA_OVERRIDES[rest] ?? formatWords(rest)];
  }

  if (code.startsWith("KEY_")) {
    const rest = code.slice(4);
    return ["Keyboard", KEY_OVERRIDES[rest] ?? formatWords(rest)];
  }

  return ["Other", code];
}

export function buttonLabel(code: string | null): string {
  if (!code) return "—";
  return classify(code)[1];
}

export interface GroupedButtonOptions {
  group: ButtonGroup;
  items: { code: string; label: string }[];
}

export function groupButtonOptions(options: string[]): GroupedButtonOptions[] {
  const buckets = new Map<ButtonGroup, { code: string; label: string }[]>();
  for (const code of options) {
    const [group, label] = classify(code);
    let list = buckets.get(group);
    if (!list) {
      list = [];
      buckets.set(group, list);
    }
    list.push({ code, label });
  }
  return GROUP_ORDER.flatMap((group) => {
    const items = buckets.get(group);
    return items && items.length > 0 ? [{ group, items }] : [];
  });
}
