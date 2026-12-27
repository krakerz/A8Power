import { useState } from "react";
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
import {
  applyUpdate,
  checkUpdate,
  ClawState,
  installRyzenadj,
  removeRyzenadj,
  restartDecky,
  setAbm,
  setDesktopOverlay,
  setScx,
  setSetting,
  setVrrBoot,
} from "../api";
import { Run } from "../useClawState";

const BACKEND_OPTIONS: SingleDropdownOption[] = [
  { data: "firmware", label: "Firmware" },
  { data: "ryzenadj", label: "ryzenadj" },
];

function ExperimentalConfirm(props: { onOK: () => void; closeModal?: () => void }) {
  return (
    <ConfirmModal
      strTitle="Enable experimental controls?"
      strOKButtonText="Enable"
      onOK={props.onOK}
      closeModal={props.closeModal}
      strDescription={
        <div>
          <p>
            Experimental controls (40 W TDP, 30–120 Hz VRR, and CPU core parking) push hardware beyond
            stock limits and can cause system instability, freezes, or display flicker.
          </p>
        </div>
      }
    />
  );
}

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

function renderInline(text: string): React.ReactNode[] {
  const tokens: React.ReactNode[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[([^\]]+)\]\([^)]+\))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) tokens.push(text.slice(last, m.index));
    const tok = m[0];
    if (tok.startsWith("`")) {
      tokens.push(
        <code
          key={m.index}
          style={{
            fontFamily: "monospace",
            fontSize: "0.92em",
            padding: "1px 4px",
            borderRadius: 3,
            background: "rgba(255,255,255,0.1)",
          }}
        >
          {tok.slice(1, -1)}
        </code>,
      );
    } else if (tok.startsWith("**")) {
      tokens.push(<strong key={m.index}>{tok.slice(2, -2)}</strong>);
    } else if (tok.startsWith("*")) {
      tokens.push(<em key={m.index}>{tok.slice(1, -1)}</em>);
    } else if (m[2]) {
      tokens.push(m[2]);
    }
    last = re.lastIndex;
  }
  if (last < text.length) tokens.push(text.slice(last));
  return tokens;
}

function MarkdownBody({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: React.ReactNode[] = [];
  let bullets: string[] = [];

  const flushBullets = (key: number) => {
    if (!bullets.length) return;
    blocks.push(
      <ul key={`ul-${key}`} style={{ margin: "4px 0 8px", paddingLeft: 18 }}>
        {bullets.map((b, i) => (
          <li key={i} style={{ marginBottom: 4 }}>
            {renderInline(b)}
          </li>
        ))}
      </ul>,
    );
    bullets = [];
  };

  lines.forEach((raw, idx) => {
    const line = raw.trim();
    if (!line) {
      flushBullets(idx);
      return;
    }
    const bullet = line.match(/^[-*]\s+(.+)$/);
    if (bullet) {
      bullets.push(bullet[1]);
      return;
    }
    flushBullets(idx);
    const heading = line.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      const level = heading[1].length;
      blocks.push(
        <div
          key={`h-${idx}`}
          style={{
            fontWeight: 600,
            fontSize: level <= 2 ? 15 : 13.5,
            marginTop: blocks.length ? 10 : 0,
            marginBottom: 4,
          }}
        >
          {renderInline(heading[2])}
        </div>,
      );
      return;
    }
    blocks.push(
      <p key={`p-${idx}`} style={{ margin: "0 0 6px" }}>
        {renderInline(line)}
      </p>,
    );
  });
  flushBullets(lines.length);

  return (
    <div style={{ maxHeight: 360, overflowY: "auto", fontSize: 13, lineHeight: 1.45, textAlign: "left" }}>
      {blocks}
    </div>
  );
}

export function AdvancedSection({ state, run }: { state: ClawState; run: Run }) {
  const [updateBusy, setUpdateBusy] = useState<"checking" | "updating" | "restarting" | null>(null);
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

  const vrr = state.vrr;
  const vrrState = vrr.base_missing
    ? "Its base boot entry is gone (kernel removed?): turn it off and on again."
    : vrr.pending
      ? vrr.first_boot === "menu"
        ? `Restart and pick "${vrr.menu_title}" in the boot menu.` +
          (vrr.can_default
            ? " It becomes the default once a boot with it works."
            : " This boot loader can't make it the default.")
        : vrr.first_boot === "deploy"
          ? "Restart to use it: it's a new system deployment, and the previous one stays in the boot menu as a fallback."
          : "Restart to use it. The first restart tries it once; if that fails, the next one boots normally."
      : vrr.booted_with && !vrr.active
        ? "Booted with it, but the driver kept 48 Hz: turn it off."
        : vrr.installed
          ? vrr.first_boot === "deploy"
            ? "Active. Turning it off makes a new deployment without it (restart needed)."
            : "Active. Pick the normal entry in the boot menu to start without it."
          : vrr.first_boot === "deploy"
            ? "Adds the corrected screen description to a new system deployment; takes effect after a restart."
            : "Adds a boot entry with a corrected screen description; takes effect after a restart.";
  const vrrDesc = vrr.supported
    ? (vrr.experimental ? `Untested on ${vrr.loader}: keep a way back (see README). ` : "") +
      "Lets VRR go down to 30 Hz instead of 48 so games under 48 fps don't judder. " +
      vrrState +
      (vrr.notice ? " " + vrr.notice : "") +
      " 30 Hz is below MSI's official floor: if the screen flickers in low-fps scenes, turn it off."
    : (vrr.reason ?? "Not supported on this screen");

  const scx = state.scx;
  const scxOptions: SingleDropdownOption[] = [
    { data: "off", label: "Off (kernel default)" },
    ...scx.schedulers.map((s) => ({ data: s, label: s.replace(/^scx_/, "") })),
  ];

  const desktopOverlay = state.desktop_overlay;
  const desktopStatusText = desktopOverlay?.running
    ? "running"
    : desktopOverlay?.binary_present
      ? desktopOverlay.autostart
        ? "enabled for Desktop Mode"
        : "off"
      : "desktop binary not installed";

  const upd = state.update;
  const targetSuffix =
    upd.targets && upd.targets.length > 1
      ? " · Decky + Desktop"
      : "";
  const driftSuffix = upd.version_drift ? " · target version sync available" : "";
  const updateDesc = (
    upd.installed_version
      ? `Updated to v${upd.installed_version} — restart Decky to apply`
      : upd.error
        ? `v${upd.current} · ${upd.error}`
        : upd.available && upd.latest
          ? `v${upd.current} · v${upd.latest} available`
          : `v${upd.current} · Up to date`
  ) + targetSuffix + driftSuffix;

  return (
    <>
      <PanelSection title="Experimental">
        <PanelSectionRow>
          <ToggleField
            label="Experimental / risky controls"
            description="Show 40 W TDP, 30–120 Hz VRR, and CPU core parking"
            checked={state.experimental_controls}
            onChange={(v) => {
              if (v) {
                showModal(<ExperimentalConfirm onOK={() => run(() => setSetting("experimental_controls", true))} />);
              } else {
                run(() => setSetting("experimental_controls", false));
              }
            }}
          />
        </PanelSectionRow>
      </PanelSection>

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
        {state.experimental_controls && (
          <PanelSectionRow>
            <ToggleField
              label="Allow up to 40 W"
              description="The firmware limit may still cap PL1 at 35 W"
              checked={state.allow_40w}
              onChange={(v) => run(() => setSetting("allow_40w", v))}
            />
          </PanelSectionRow>
        )}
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

      {(state.experimental_controls || state.abm.supported) && (
        <PanelSection title="Display">
          {state.experimental_controls && (
            <>
              <PanelSectionRow>
                <ToggleField
                  label={vrr.experimental ? "VRR from 30 Hz (experimental)" : "VRR from 30 Hz"}
                  description={vrrDesc}
                  checked={vrr.installed}
                  disabled={!vrr.supported}
                  onChange={(v) => run(() => setVrrBoot(v))}
                />
              </PanelSectionRow>
              {vrr.supported && vrr.range && (
                <PanelSectionRow>
                  <Field description={`Active range: ${vrr.range[0]}\u2013${vrr.range[1]} Hz`} />
                </PanelSectionRow>
              )}
            </>
          )}
          {state.abm.supported && (
            <PanelSectionRow>
              <DropdownItem
                layout="below"
                label="Panel power savings (ABM)"
                description="Dims backlight and adjusts contrast to save battery. Pick Off to prevent colour washout in Eco mode."
                rgOptions={[
                  { data: "auto", label: "Auto (system default)" },
                  { data: 0, label: "Off (0 — accurate colours)" },
                  { data: 1, label: "Level 1 (minimal)" },
                  { data: 2, label: "Level 2 (balanced)" },
                  { data: 3, label: "Level 3 (strong)" },
                  { data: 4, label: "Level 4 (maximum saving)" },
                ]}
                selectedOption={state.abm.saved ?? "auto"}
                onChange={(opt) => run(() => setAbm(opt.data === "auto" ? null : Number(opt.data)))}
              />
            </PanelSectionRow>
          )}
        </PanelSection>
      )}

      {scx.supported && (
        <PanelSection title="CPU Scheduler">
          <PanelSectionRow>
            <DropdownItem
              label="Scheduler"
              description={scx.current ? "Saved to /etc/scx_loader.toml" : "Using kernel default scheduler"}
              layout="below"
              rgOptions={scxOptions}
              selectedOption={scx.current ?? "off"}
              onChange={(opt) => run(() => setScx(opt.data === "off" ? null : String(opt.data)))}
            />
          </PanelSectionRow>
          {scx.current !== null && scx.modes.length > 1 && (
            <PanelSectionRow>
              <DropdownItem
                label="Mode"
                layout="below"
                rgOptions={scx.modes.map((m) => ({ data: m, label: m }))}
                selectedOption={scx.mode ?? scx.modes[0]}
                onChange={(opt) => run(() => setScx(scx.current, String(opt.data)))}
              />
            </PanelSectionRow>
          )}
        </PanelSection>
      )}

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

      <PanelSection title="Desktop Mode">
        <PanelSectionRow>
          <ToggleField
            label="Desktop overlay"
            description="Right-edge overlay and system tray in Desktop Mode (independent desktop presets)"
            checked={Boolean(desktopOverlay?.autostart)}
            disabled={!desktopOverlay?.binary_present}
            onChange={(v) => run(() => setDesktopOverlay(v))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <Field
            label="Shortcut"
            description={`${desktopOverlay?.qam_shortcut ?? "Quick Settings (QAM)"} · ${desktopStatusText}`}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Updates">
        <PanelSectionRow>
          <Field label="Version" description={updateDesc} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Check for updates on startup"
            checked={upd.check_updates}
            onChange={(v) => run(() => setSetting("check_updates", v))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          {upd.installed_version ? (
            <ButtonItem
              layout="below"
              disabled={updateBusy !== null}
              onClick={async () => {
                setUpdateBusy("restarting");
                try {
                  await run(() => restartDecky());
                } finally {
                  setUpdateBusy(null);
                }
              }}
            >
              {updateBusy === "restarting" ? "Restarting Decky..." : "Restart Decky"}
            </ButtonItem>
          ) : upd.available && upd.latest ? (
            <ButtonItem
              layout="below"
              disabled={updateBusy !== null}
              onClick={async () => {
                setUpdateBusy("updating");
                try {
                  await run(() => applyUpdate(), `Updated to v${upd.latest}`);
                } finally {
                  setUpdateBusy(null);
                }
              }}
            >
              {updateBusy === "updating" ? `Updating to v${upd.latest}...` : `Update to v${upd.latest}`}
            </ButtonItem>
          ) : (
            <ButtonItem
              layout="below"
              disabled={updateBusy !== null}
              onClick={async () => {
                setUpdateBusy("checking");
                try {
                  await run(() => checkUpdate());
                } finally {
                  setUpdateBusy(null);
                }
              }}
            >
              {updateBusy === "checking" ? "Checking..." : "Check for updates"}
            </ButtonItem>
          )}
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            onClick={() =>
              showModal(
                <ConfirmModal
                  bAlertDialog
                  strTitle={`Changelog — v${upd.release_notes_version ?? upd.current}`}
                  strOKButtonText="Close"
                  strDescription={
                    upd.release_notes ? (
                      <MarkdownBody text={upd.release_notes} />
                    ) : (
                      <div style={{ fontSize: 13 }}>
                        No changelog available. Check for updates to fetch the latest release notes.
                      </div>
                    )
                  }
                />,
              )
            }
          >
            Changelog
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}
