import {
  ButtonItem,
  DialogBody,
  DialogButton,
  DialogControlsSection,
  DialogHeader,
  DropdownItem,
  Field,
  Focusable,
  ModalRoot,
  PanelSection,
  PanelSectionRow,
  SingleDropdownOption,
  SliderField,
  ToggleField,
} from "@decky/ui";
import { ChevronDown, ChevronUp } from "lucide-react";
import { useState } from "react";
import { ClawState, RgbMode, RgbPoint, setRgb, setRgbBlend, setRgbMode, setRgbPoints } from "../api";
import { showModalKeepFocus } from "../modalFocus";
import { Run, useDebouncedValue } from "../useClawState";

const PRESET_SWATCHES: { name: string; pct: [number, number, number] }[] = [
  { name: "White", pct: [100, 100, 100] },
  { name: "Red", pct: [100, 0, 0] },
  { name: "Orange", pct: [100, 50, 0] },
  { name: "Yellow", pct: [100, 100, 0] },
  { name: "Green", pct: [0, 100, 0] },
  { name: "Cyan", pct: [0, 100, 100] },
  { name: "Blue", pct: [0, 0, 100] },
  { name: "Purple", pct: [60, 0, 100] },
  { name: "Pink", pct: [100, 20, 60] },
];

const MODE_OPTIONS: SingleDropdownOption[] = [
  { data: "static", label: "Static colour" },
  { data: "battery", label: "Battery level" },
  { data: "power", label: "Power draw" },
];

const DEFAULT_POINTS_PCT: Record<"battery" | "power", RgbPoint[]> = {
  battery: [
    { at: 0, color: [100, 0, 0] },
    { at: 15, color: [100, 40, 0] },
    { at: 30, color: [100, 100, 0] },
    { at: 60, color: [0, 100, 0] },
  ],
  power: [
    { at: 0, color: [0, 100, 0] },
    { at: 12, color: [100, 100, 0] },
    { at: 18, color: [100, 40, 0] },
    { at: 25, color: [100, 0, 0] },
  ],
};

function capitalize(s: string): string {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

function scaleChannel(pct: number, maxColor: number): number {
  return Math.round((pct / 100) * maxColor);
}

function toCssRgb([r, g, b]: [number, number, number], maxColor: number): string {
  return `rgb(${Math.round((r / maxColor) * 255)}, ${Math.round((g / maxColor) * 255)}, ${Math.round((b / maxColor) * 255)})`;
}

function defaultPoints(mode: "battery" | "power", maxColor: number): RgbPoint[] {
  return DEFAULT_POINTS_PCT[mode].map((p) => ({
    at: p.at,
    color: [
      scaleChannel(p.color[0], maxColor),
      scaleChannel(p.color[1], maxColor),
      scaleChannel(p.color[2], maxColor),
    ],
  }));
}

function nextPointForAdd(points: RgbPoint[], maxAt: number, maxColor: number): RgbPoint {
  if (points.length === 0) {
    return { at: 0, color: [maxColor, maxColor, maxColor] };
  }
  if (points.length === 1) {
    const last = points[0];
    const at = last.at + 10 <= maxAt ? last.at + 10 : Math.max(0, last.at - 10);
    return { at, color: [...last.color] };
  }
  const prev = points[points.length - 2];
  const last = points[points.length - 1];
  const mid = Math.floor((prev.at + last.at) / 2);
  if (mid > prev.at && mid < last.at) {
    return { at: mid, color: [...last.color] };
  }
  if (last.at < maxAt) {
    return { at: Math.min(maxAt, last.at + 10), color: [...last.color] };
  }
  // Find the largest available gap so we avoid suggesting a duplicate when the tail is full.
  let bestAt = last.at;
  let bestGap = 0;
  if (points[0].at > 0) {
    bestGap = points[0].at;
    bestAt = Math.floor(points[0].at / 2);
  }
  for (let i = 1; i < points.length; i++) {
    const gap = points[i].at - points[i - 1].at;
    if (gap > bestGap && gap > 1) {
      bestGap = gap;
      bestAt = Math.floor((points[i - 1].at + points[i].at) / 2);
    }
  }
  return { at: bestAt, color: [...last.color] };
}

export function DebouncedSlider(props: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  suffix?: string;
  onPush: (v: number) => void;
}) {
  const [local, change] = useDebouncedValue(props.value, props.onPush);
  return (
    <PanelSectionRow>
      <SliderField
        label={props.label}
        value={local}
        min={props.min}
        max={props.max}
        step={props.step ?? 1}
        showValue
        valueSuffix={props.suffix}
        onChange={change}
      />
    </PanelSectionRow>
  );
}

function ColorSwatch({
  color,
  maxColor,
  size = 18,
}: {
  color: [number, number, number];
  maxColor: number;
  size?: number;
}) {
  return (
    <span
      style={{
        display: "inline-block",
        width: size,
        height: size,
        borderRadius: "50%",
        backgroundColor: toCssRgb(color, maxColor),
        border: "1px solid rgba(255, 255, 255, 0.25)",
        flexShrink: 0,
        boxSizing: "border-box",
      }}
    />
  );
}

function PresetSwatchRow({
  color,
  maxColor,
  onSelect,
}: {
  color: [number, number, number];
  maxColor: number;
  onSelect: (next: [number, number, number]) => void;
}) {
  return (
    <Field label="Colour" childrenLayout="below">
      <Focusable
        flow-children="horizontal"
        style={{
          display: "flex",
          flexWrap: "wrap",
          gap: 8,
          padding: "4px 0",
        }}
      >
        {PRESET_SWATCHES.map(({ name, pct }) => {
          const target: [number, number, number] = [
            scaleChannel(pct[0], maxColor),
            scaleChannel(pct[1], maxColor),
            scaleChannel(pct[2], maxColor),
          ];
          const active =
            color[0] === target[0] && color[1] === target[1] && color[2] === target[2];
          return (
            <Focusable
              key={name}
              title={name}
              aria-label={name}
              onActivate={() => onSelect(target)}
              onClick={() => onSelect(target)}
              style={{
                width: 22,
                height: 22,
                borderRadius: "50%",
                backgroundColor: toCssRgb(target, maxColor),
                border: "1px solid rgba(255, 255, 255, 0.25)",
                outline: active ? "2px solid #ffffff" : "none",
                outlineOffset: 2,
                cursor: "pointer",
                boxSizing: "border-box",
              }}
            >
              {null}
            </Focusable>
          );
        })}
      </Focusable>
    </Field>
  );
}

function PointEditorModal({
  mode,
  points,
  editIndex,
  initialPoint,
  maxAt,
  maxColor,
  onSave,
  closeModal,
}: {
  mode: "battery" | "power";
  points: RgbPoint[];
  editIndex: number | null;
  initialPoint: RgbPoint;
  maxAt: number;
  maxColor: number;
  onSave: (nextPoints: RgbPoint[]) => void;
  closeModal?: () => void;
}) {
  const [at, setAt] = useState(initialPoint.at);
  const [color, setColor] = useState<[number, number, number]>(initialPoint.color);

  const unit = mode === "battery" ? "%" : "W";
  const duplicate = points.some((p, i) => i !== editIndex && p.at === at);

  const handleSave = () => {
    if (duplicate) return;
    const edited: RgbPoint = { at, color };
    const next =
      editIndex === null
        ? [...points, edited]
        : points.map((p, i) => (i === editIndex ? edited : p));
    next.sort((a, b) => a.at - b.at);
    onSave(next);
    closeModal?.();
  };

  const handleRemove = () => {
    if (editIndex === null || points.length <= 1) return;
    onSave(points.filter((_, i) => i !== editIndex));
    closeModal?.();
  };

  return (
    <ModalRoot onCancel={closeModal} onEscKeypress={closeModal} closeModal={closeModal}>
      <DialogHeader>{editIndex === null ? "Add point" : "Edit point"}</DialogHeader>
      <DialogBody>
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <Field label={`From ${at} ${unit}`} padding="compact" childrenContainerWidth="min">
            <ColorSwatch color={color} maxColor={maxColor} size={20} />
          </Field>

          <SliderField
            label={mode === "battery" ? "Battery level" : "Power draw"}
            value={at}
            min={0}
            max={maxAt}
            step={1}
            showValue
            valueSuffix={` ${unit}`}
            onChange={setAt}
          />

          {duplicate && (
            <div style={{ color: "#ff7b72", fontSize: 12, padding: "0 4px 4px" }}>
              A point at {at} {unit} already exists.
            </div>
          )}

          <PresetSwatchRow color={color} maxColor={maxColor} onSelect={setColor} />

          <SliderField
            label="Red"
            value={color[0]}
            min={0}
            max={maxColor}
            step={1}
            showValue
            onChange={(v) => setColor([v, color[1], color[2]])}
          />
          <SliderField
            label="Green"
            value={color[1]}
            min={0}
            max={maxColor}
            step={1}
            showValue
            onChange={(v) => setColor([color[0], v, color[2]])}
          />
          <SliderField
            label="Blue"
            value={color[2]}
            min={0}
            max={maxColor}
            step={1}
            showValue
            onChange={(v) => setColor([color[0], color[1], v])}
          />
        </div>

        <DialogControlsSection style={{ marginTop: 12 }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <DialogButton disabled={duplicate} onClick={handleSave}>
              Save
            </DialogButton>
            {editIndex !== null && (
              <DialogButton disabled={points.length <= 1} onClick={handleRemove}>
                Remove point
              </DialogButton>
            )}
            <DialogButton onClick={closeModal}>Cancel</DialogButton>
          </div>
        </DialogControlsSection>
      </DialogBody>
    </ModalRoot>
  );
}

export function LightsSection({ state, run }: { state: ClawState; run: Run }) {
  const rgb = state.rgb;
  const [customOpen, setCustomOpen] = useState(false);

  if (rgb.locked_by) {
    return (
      <PanelSection title="Lights">
        <PanelSectionRow>
          <Field label={`Locked: ${rgb.locked_by} is managing the lights`} />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const vals = rgb.saved ?? rgb.current;
  const maxBrightness = rgb.max_brightness ?? 100;
  const maxColor = rgb.max_color ?? 100;
  const enabled = vals?.enabled ?? true;
  const effect = vals?.effect ?? rgb.effects[0] ?? "";
  const brightness = vals?.brightness ?? Math.round(maxBrightness / 2);
  const speed = vals?.speed ?? rgb.speed_range?.[0] ?? 0;
  const color: [number, number, number] = vals?.color ?? [maxColor, maxColor, maxColor];

  const effectOptions: SingleDropdownOption[] = rgb.effects.map((e) => ({
    data: e,
    label: capitalize(e),
  }));

  const pushColor = (next: [number, number, number]) => run(() => setRgb({ color: next }));

  const dynamicMode = rgb.mode === "battery" || rgb.mode === "power" ? rgb.mode : null;
  const points = dynamicMode ? rgb.points[dynamicMode] : [];
  const unit = dynamicMode === "battery" ? "%" : "W";
  const maxAt = dynamicMode === "battery" ? 100 : rgb.power_max;
  const liveVal = dynamicMode === "battery" ? rgb.live.battery : rgb.live.power;
  const liveText =
    liveVal === null
      ? "—"
      : dynamicMode === "battery"
        ? `${Math.round(liveVal)} %`
        : `${liveVal.toFixed(1)} W`;

  const openPointModal = (editIndex: number | null, initialPoint: RgbPoint) => {
    if (!dynamicMode) return;
    showModalKeepFocus(
      <PointEditorModal
        mode={dynamicMode}
        points={points}
        editIndex={editIndex}
        initialPoint={initialPoint}
        maxAt={maxAt}
        maxColor={maxColor}
        onSave={(next) => run(() => setRgbPoints(dynamicMode, next))}
      />,
    );
  };

  return (
    <PanelSection title="Lights">
      <PanelSectionRow>
        <ToggleField
          label="Lights on"
          checked={enabled}
          onChange={(v) => run(() => setRgb({ enabled: v }))}
        />
      </PanelSectionRow>

      <PanelSectionRow>
        <DropdownItem
          label="Mode"
          rgOptions={MODE_OPTIONS}
          selectedOption={rgb.mode}
          onChange={(opt) => run(() => setRgbMode(opt.data as RgbMode))}
        />
      </PanelSectionRow>

      {effectOptions.length > 0 && (
        <PanelSectionRow>
          <DropdownItem
            label="Effect"
            rgOptions={effectOptions}
            selectedOption={effect}
            onChange={(opt) => run(() => setRgb({ effect: opt.data as string }))}
          />
        </PanelSectionRow>
      )}

      <DebouncedSlider
        label="Brightness"
        value={brightness}
        min={0}
        max={maxBrightness}
        onPush={(v) => run(() => setRgb({ brightness: v }))}
      />

      {rgb.speed_range && effect.toLowerCase() !== "monocolor" && (
        <DebouncedSlider
          label="Speed"
          value={speed}
          min={rgb.speed_range[0]}
          max={rgb.speed_range[1]}
          onPush={(v) => run(() => setRgb({ speed: v }))}
        />
      )}

      {dynamicMode === null ? (
        <>
          <PanelSectionRow>
            <PresetSwatchRow color={color} maxColor={maxColor} onSelect={pushColor} />
          </PanelSectionRow>

          <PanelSectionRow>
            <ButtonItem
              layout="below"
              bottomSeparator={customOpen ? "none" : "standard"}
              onClick={() => setCustomOpen((o) => !o)}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 8,
                  width: "100%",
                  minWidth: 0,
                }}
              >
                <span
                  style={{
                    minWidth: 0,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  Custom colour
                </span>
                {customOpen ? <ChevronUp size={18} style={{ flexShrink: 0 }} /> : <ChevronDown size={18} style={{ flexShrink: 0 }} />}
              </div>
            </ButtonItem>
          </PanelSectionRow>

          {customOpen && (
            <>
              <DebouncedSlider
                label="Red"
                value={color[0]}
                min={0}
                max={maxColor}
                onPush={(v) => pushColor([v, color[1], color[2]])}
              />
              <DebouncedSlider
                label="Green"
                value={color[1]}
                min={0}
                max={maxColor}
                onPush={(v) => pushColor([color[0], v, color[2]])}
              />
              <DebouncedSlider
                label="Blue"
                value={color[2]}
                min={0}
                max={maxColor}
                onPush={(v) => pushColor([color[0], color[1], v])}
              />
            </>
          )}
        </>
      ) : (
        <>
          <PanelSectionRow>
            <Field label="Now" childrenContainerWidth="min">
              <div style={{ display: "flex", alignItems: "center", gap: 8, whiteSpace: "nowrap" }}>
                <span>{liveText}</span>
                {rgb.computed && (
                  <>
                    <span style={{ opacity: 0.7 }}>→</span>
                    <ColorSwatch color={rgb.computed} maxColor={maxColor} size={18} />
                  </>
                )}
              </div>
            </Field>
          </PanelSectionRow>

          {points.map((pt, idx) => (
            <PanelSectionRow key={`${dynamicMode}-${pt.at}`}>
              <ButtonItem layout="below" onClick={() => openPointModal(idx, pt)}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 8,
                    width: "100%",
                    minWidth: 0,
                  }}
                >
                  <span
                    style={{
                      minWidth: 0,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    From {pt.at} {unit}
                  </span>
                  <ColorSwatch color={pt.color} maxColor={maxColor} size={18} />
                </div>
              </ButtonItem>
            </PanelSectionRow>
          ))}

          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={points.length >= 8}
              onClick={() => openPointModal(null, nextPointForAdd(points, maxAt, maxColor))}
            >
              Add point
            </ButtonItem>
          </PanelSectionRow>

          <PanelSectionRow>
            <ToggleField
              label="Blend colours between points"
              checked={rgb.blend}
              onChange={(v) => run(() => setRgbBlend(v))}
            />
          </PanelSectionRow>

          <PanelSectionRow>
            <ButtonItem
              layout="below"
              onClick={() => run(() => setRgbPoints(dynamicMode, defaultPoints(dynamicMode, maxColor)))}
            >
              Reset points
            </ButtonItem>
          </PanelSectionRow>
        </>
      )}
    </PanelSection>
  );
}
