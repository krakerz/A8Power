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
  showModal,
  SingleDropdownOption,
  SliderField,
  ToggleField,
} from "@decky/ui";
import { Check, ChevronDown, ChevronUp } from "lucide-react";
import { useRef, useState } from "react";
import { ButtonName, ClawState, setButton, setRgb, setRumble } from "../api";
import { buttonLabel, groupButtonOptions } from "../buttonLabels";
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

function capitalize(s: string): string {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

function DebouncedSlider(props: {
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

function ButtonPickerModal({
  button,
  current,
  options,
  onSelect,
  closeModal,
}: {
  button: ButtonName;
  current: string | null;
  options: string[];
  onSelect: (code: string) => void;
  closeModal?: () => void;
}) {
  const groups = groupButtonOptions(options);
  return (
    <ModalRoot onCancel={closeModal} onEscKeypress={closeModal} closeModal={closeModal}>
      <DialogHeader>{button.toUpperCase()} Mapping</DialogHeader>
      <DialogBody>
        <div style={{ maxHeight: "55vh", overflowY: "auto", paddingRight: 4 }}>
          <Focusable style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {groups.map(({ group, items }) => (
              <div key={group} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <div
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    color: "rgba(255, 255, 255, 0.65)",
                    letterSpacing: 0.3,
                    padding: "6px 4px 2px",
                  }}
                >
                  {group}
                </div>
                {items.map(({ code, label }) => {
                  const selected = code === current;
                  return (
                    <DialogButton
                      key={code}
                      style={{
                        width: "100%",
                        minHeight: 40,
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 10,
                        padding: "8px 12px",
                        textAlign: "left",
                        border: selected ? "1px solid rgba(120, 180, 255, 0.75)" : undefined,
                        background: selected ? "rgba(120, 180, 255, 0.16)" : undefined,
                      }}
                      onClick={() => {
                        onSelect(code);
                        closeModal?.();
                      }}
                    >
                      <span>{label}</span>
                      {selected && <Check size={16} />}
                    </DialogButton>
                  );
                })}
              </div>
            ))}
          </Focusable>
        </div>
        <DialogControlsSection style={{ marginTop: 12 }}>
          <DialogButton onClick={closeModal}>Cancel</DialogButton>
        </DialogControlsSection>
      </DialogBody>
    </ModalRoot>
  );
}

function LightsSection({ state, run }: { state: ClawState; run: Run }) {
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

  const scaleChannel = (pct: number) => Math.round((pct / 100) * maxColor);
  const toCssRgb = ([r, g, b]: [number, number, number]) =>
    `rgb(${Math.round((r / maxColor) * 255)}, ${Math.round((g / maxColor) * 255)}, ${Math.round((b / maxColor) * 255)})`;

  const pushColor = (next: [number, number, number]) => run(() => setRgb({ color: next }));

  return (
    <PanelSection title="Lights">
      <PanelSectionRow>
        <ToggleField
          label="Lights on"
          checked={enabled}
          onChange={(v) => run(() => setRgb({ enabled: v }))}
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

      <PanelSectionRow>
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
                scaleChannel(pct[0]),
                scaleChannel(pct[1]),
                scaleChannel(pct[2]),
              ];
              const active =
                color[0] === target[0] && color[1] === target[1] && color[2] === target[2];
              return (
                <Focusable
                  key={name}
                  title={name}
                  aria-label={name}
                  onActivate={() => pushColor(target)}
                  onClick={() => pushColor(target)}
                  style={{
                    width: 22,
                    height: 22,
                    borderRadius: "50%",
                    backgroundColor: toCssRgb(target),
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
              width: "100%",
            }}
          >
            <span>Custom colour</span>
            {customOpen ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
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
    </PanelSection>
  );
}

export function ControllerSection({ state, run }: { state: ClawState; run: Run }) {
  const c = state.controller;
  const rumbleLeft = c.rumble_profile?.left ?? c.rumble?.left ?? c.rumble_default;
  const rumbleRight = c.rumble_profile?.right ?? c.rumble?.right ?? c.rumble_default;
  const latestRumble = useRef({ left: rumbleLeft, right: rumbleRight });
  latestRumble.current = { left: rumbleLeft, right: rumbleRight };

  if (!c.available) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label="Controller settings unavailable" />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const [rMin, rMax] = c.rumble_range ?? [0, 100];
  const perProfile = state.per_game_profiles || state.ac_profiles;

  return (
    <>
      <PanelSection title="Rumble">
        {perProfile && (
          <PanelSectionRow>
            <Field description="Saved per game / power source" />
          </PanelSectionRow>
        )}
        <DebouncedSlider
          label="Left"
          value={rumbleLeft}
          min={rMin}
          max={rMax}
          step={5}
          suffix=" %"
          onPush={(v) => {
            latestRumble.current.left = v;
            run(() => setRumble(v, latestRumble.current.right));
          }}
        />
        <DebouncedSlider
          label="Right"
          value={rumbleRight}
          min={rMin}
          max={rMax}
          step={5}
          suffix=" %"
          onPush={(v) => {
            latestRumble.current.right = v;
            run(() => setRumble(latestRumble.current.left, v));
          }}
        />
        {c.rumble_profile !== null && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => run(() => setRumble(null, null))}>
              Default rumble
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Back buttons">
        {(["m1", "m2"] as ButtonName[]).map((btn) => {
          const current = c.buttons[btn];
          const canRestore = c.buttons_saved[btn] !== null && c.buttons_original[btn] !== null;
          return (
            <div key={btn}>
              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  onClick={() =>
                    showModal(
                      <ButtonPickerModal
                        button={btn}
                        current={current}
                        options={c.options}
                        onSelect={(code) => run(() => setButton(btn, code))}
                      />,
                    )
                  }
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      width: "100%",
                    }}
                  >
                    <span>{btn.toUpperCase()}</span>
                    <span style={{ opacity: 0.7 }}>{buttonLabel(current)}</span>
                  </div>
                </ButtonItem>
              </PanelSectionRow>
              {canRestore && (
                <PanelSectionRow>
                  <ButtonItem layout="below" onClick={() => run(() => setButton(btn, null))}>
                    Restore original
                  </ButtonItem>
                </PanelSectionRow>
              )}
            </div>
          );
        })}
      </PanelSection>

      {state.rgb.control && <LightsSection state={state} run={run} />}
    </>
  );
}
