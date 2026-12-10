import {
  ButtonItem,
  ConfirmModal,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  showModal,
  SingleDropdownOption,
  ToggleField,
} from "@decky/ui";
import { ClawState, installRyzenadj, removeRyzenadj, setSetting } from "../api";
import { Run } from "../useClawState";

const BACKEND_OPTIONS: SingleDropdownOption[] = [
  { data: "firmware", label: "Firmware" },
  { data: "ryzenadj", label: "ryzenadj" },
];

function InstallConfirm(props: { state: ClawState; onOK: () => void; closeModal?: () => void }) {
  const r = props.state.backend.ryzenadj;
  return (
    <ConfirmModal
      strTitle="Download ryzenadj?"
      strOKButtonText="Download"
      onOK={props.onOK}
      closeModal={props.closeModal}
      strDescription={
        <div>
          <p>A8Power will download ryzenadj {r.download_version} (not bundled) and check its SHA-256 before use.</p>
          <p>Source: {r.download_url}</p>
          <p>
            Project: {r.source_url} · License: {r.license} ({r.license_url})
          </p>
        </div>
      }
    />
  );
}

export function AdvancedSection({ state, run }: { state: ClawState; run: Run }) {
  const r = state.backend.ryzenadj;
  const backend = state.backend.name;
  const owner = state.locked_by;

  const backendDesc = owner
    ? `Locked: ${owner} is managing TDP`
    : !r.installed
      ? "Install ryzenadj below to enable"
      : backend === "ryzenadj"
        ? `Using ryzenadj ${r.version ?? ""}`
        : "Using MSI firmware (default)";

  const rgbOwner = state.rgb.locked_by;
  const rgbDesc = rgbOwner
    ? `Locked: ${rgbOwner} is managing the lights`
    : "Turn off if another plugin (e.g. HueSync) controls the joystick lights";

  return (
    <>
      <PanelSection title="TDP Settings">
        <PanelSectionRow>
          <DropdownItem
            label="TDP backend"
            description={backendDesc}
            rgOptions={BACKEND_OPTIONS}
            selectedOption={backend}
            disabled={!r.installed || !!owner}
            onChange={(opt) => run(() => setSetting("tdp_backend", opt.data))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Allow up to 40 W"
            description="The firmware limit may still cap PL1 at 35 W"
            checked={state.allow_40w}
            onChange={(v) => run(() => setSetting("allow_40w", v))}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Lights">
        <PanelSectionRow>
          <ToggleField
            label="RGB light control"
            description={rgbDesc}
            checked={state.rgb.control}
            disabled={!!rgbOwner}
            onChange={(v) => run(() => setSetting("rgb_control", v))}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="ryzenadj">
        {r.system_available && (
          <PanelSectionRow>
            <ToggleField
              label="Use system ryzenadj"
              checked={r.use_system}
              onChange={(v) => run(() => setSetting("use_system_ryzenadj", v))}
            />
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <Field
            label="Status"
            description={`${r.installed ? `installed (${r.version}, ${r.source})` : "not installed"} · ${r.license}`}
          />
        </PanelSectionRow>
        {!r.installed && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              onClick={() =>
                showModal(<InstallConfirm state={state} onOK={() => run(() => installRyzenadj())} />)
              }
            >
              Download ryzenadj {r.download_version}
            </ButtonItem>
          </PanelSectionRow>
        )}
        {r.installed && r.source === "download" && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => run(() => removeRyzenadj())}>
              Remove ryzenadj
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>
    </>
  );
}
