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
} from "@decky/ui";
import { Check } from "lucide-react";
import { useRef } from "react";
import { ButtonName, ClawState, setButton, setControllerTarget, setRumble } from "../api";
import { buttonLabel, groupButtonOptions } from "../buttonLabels";
import { showModalKeepFocus } from "../modalFocus";
import { Run } from "../useClawState";
import { DebouncedSlider, LightsSection } from "./LightsSection";

// MSI firmware defaults; InputPlumber maps these keys to the back buttons.
const FACTORY_KEYS: Record<ButtonName, string> = { m1: "KEY_RIGHTBRACE", m2: "KEY_LEFTBRACE" };

const EMULATION_LABELS: Record<string, string> = {
  "xbox-elite": "Xbox Elite (no gyro)",
  "ds5-edge": "DualSense Edge (gyro)",
  deck: "Steam Deck (gyro)",
};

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

export function ControllerSection({ state, run }: { state: ClawState; run: Run }) {
  const c = state.controller;
  const rumbleLeft = c.rumble_profile?.left ?? c.rumble?.left ?? c.rumble_default;
  const rumbleRight = c.rumble_profile?.right ?? c.rumble?.right ?? c.rumble_default;
  const latestRumble = useRef({ left: rumbleLeft, right: rumbleRight });
  latestRumble.current = { left: rumbleLeft, right: rumbleRight };

  const emulationOptions = c.emulation.targets.map((t) => ({
    data: t,
    label: EMULATION_LABELS[t] ?? t,
  }));

  const emulationSection = c.emulation.available && (
    <PanelSection title="Controller emulation">
      <PanelSectionRow>
        <DropdownItem
          label="Emulated controller"
          description="Switch to DualSense Edge or Steam Deck to enable the built-in gyro in Steam Input. Reconnects the virtual controller."
          layout="below"
          rgOptions={emulationOptions}
          selectedOption={c.emulation.current ?? "xbox-elite"}
          onChange={(opt) => run(() => setControllerTarget(String(opt.data)))}
        />
      </PanelSectionRow>
    </PanelSection>
  );

  if (!c.available) {
    return (
      <>
        {emulationSection}
        <PanelSection>
          <PanelSectionRow>
            <Field label="Controller settings unavailable" />
          </PanelSectionRow>
        </PanelSection>
        {state.rgb.control && <LightsSection state={state} run={run} />}
      </>
    );
  }

  const [rMin, rMax] = c.rumble_range ?? [0, 100];
  const perProfile = state.per_game_profiles || state.ac_profiles;

  return (
    <>
      {emulationSection}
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
        <PanelSectionRow>
          <Field
            description={
              "The factory keys ([ and ]) are what InputPlumber turns into back buttons for Steam Input. " +
              "Change them only if you don't use Steam Input for M1/M2: the back buttons may stop working there."
            }
          />
        </PanelSectionRow>
        {(["m1", "m2"] as ButtonName[]).map((btn) => {
          const current = c.buttons[btn];
          const canRestore = c.buttons_saved[btn] !== null && c.buttons_original[btn] !== null;
          return (
            <div key={btn}>
              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  onClick={() =>
                    showModalKeepFocus(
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
                    <span style={{ opacity: 0.7 }}>
                      {buttonLabel(current)}
                      {current === FACTORY_KEYS[btn] ? " (factory)" : ""}
                    </span>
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
