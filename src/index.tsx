import { definePlugin } from "@decky/api";
import { Field, PanelSection, PanelSectionRow, staticClasses, Tabs } from "@decky/ui";
import { Activity, BatteryCharging, Gamepad2, Settings, Zap } from "lucide-react";
import { FocusEvent, ReactNode, useEffect, useState } from "react";
import { ClawIcon } from "./components/ClawIcon";
import { AdvancedSection } from "./components/AdvancedSection";
import { BatterySection } from "./components/BatterySection";
import { ControllerSection } from "./components/ControllerSection";
import { InfoSection } from "./components/InfoSection";
import { PowerSection } from "./components/PowerSection";
import { getVersion, setActiveGame } from "./api";
import { notify, useClawState } from "./useClawState";

const tabStyles = `
  .a8power-tabs > div > div:first-child {
    background: #0D141C;
    box-shadow: none;
    backdrop-filter: none;
  }

  .a8power-tabs [role="tabpanel"] {
    padding-left: 8px !important;
    padding-right: 8px !important;
  }

  .a8power-tabs .a8power-tab-content {
    padding-bottom: 96px;
  }

  .a8power-tabs .SliderControlPanelGroup {
    padding-right: 16px;
    box-sizing: border-box;
  }

  .a8power-tabs [role="tablist"] {
    display: flex;
    flex-wrap: nowrap;
    justify-content: center;
  }

  .a8power-tabs [role="tablist"] > div,
  .a8power-tabs [role="tablist"] > div > div {
    flex: 1 1 auto;
  }

  .a8power-tabs [role="tab"] {
    flex: 1 1 0;
    min-width: 0;
    box-sizing: border-box;
    padding-left: 6px !important;
    padding-right: 6px !important;
    display: flex !important;
    align-items: center;
    justify-content: center;
  }

  .a8power-tabs [role="tab"] svg {
    display: block;
    margin: 0;
  }

  .a8power-tabs--content-focused [role="tablist"][aria-orientation="horizontal"],
  .a8power-tabs--content-focused [role="tablist"][aria-orientation="horizontal"] > div,
  .a8power-tabs--content-focused [role="tablist"][aria-orientation="horizontal"] > div > div,
  .a8power-tabs--content-focused [role="tablist"][aria-orientation="horizontal"] [role="tab"] {
    animation: none !important;
    transition: none !important;
  }

  .a8power-tabs--content-focused [role="tablist"][aria-orientation="horizontal"] > div > div {
    scroll-behavior: auto !important;
    scroll-snap-type: none !important;
  }
`;

const tabIcons = {
  power: <Zap size={22} strokeWidth={2.5} />,
  battery: <BatteryCharging size={22} strokeWidth={2.5} />,
  controller: <Gamepad2 size={22} strokeWidth={2.5} />,
  info: <Activity size={22} strokeWidth={2.5} />,
  settings: <Settings size={22} strokeWidth={2.5} />,
};

// Same sizing as Decky LSFG-VK: a fixed calc() height fit the in-game QAM but clipped the
// library view; 95% plus bottom padding scrolls clear of Steam's footer in both.
const PANEL_HEIGHT = "95%";

// Kept outside React state: Steam unmounts the panel while a modal is open, and a fresh mount
// would otherwise fall back to the first tab.
let activeTab = "power";

function Content() {
  const { state, error, run } = useClawState();
  const [tab, setTabState] = useState(activeTab);
  const setTab = (id: string) => {
    activeTab = id;
    setTabState(id);
  };
  const [contentFocused, setContentFocused] = useState(false);

  if (!state) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label={error ? "Error" : "Loading..."} description={error ?? undefined} />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const errorBanner = error ? (
    <PanelSection>
      <PanelSectionRow>
        <Field label="Error" description={error} />
      </PanelSectionRow>
    </PanelSection>
  ) : null;

  const updateBanner = state.update.installed_version ? (
    <PanelSection>
      <PanelSectionRow>
        <Field
          label="Update ready"
          description={`Updated to v${state.update.installed_version} — restart Decky in Settings to apply`}
        />
      </PanelSectionRow>
    </PanelSection>
  ) : state.update.available && state.update.latest ? (
    <PanelSection>
      <PanelSectionRow>
        <Field label="Update available" description={`v${state.update.latest} is available (update in Settings)`} />
      </PanelSectionRow>
    </PanelSection>
  ) : null;

  const tabContent = (body: ReactNode) => (
    <div className="a8power-tab-content">
      {errorBanner}
      {updateBanner}
      {body}
    </div>
  );

  const tabs = [
    {
      id: "power",
      title: tabIcons.power as unknown as string,
      content: tabContent(<PowerSection state={state} run={run} />),
    },
    {
      id: "battery",
      title: tabIcons.battery as unknown as string,
      content: tabContent(<BatterySection state={state} run={run} />),
    },
    {
      id: "controller",
      title: tabIcons.controller as unknown as string,
      content: tabContent(<ControllerSection state={state} run={run} />),
    },
    {
      id: "info",
      title: tabIcons.info as unknown as string,
      content: tabContent(<InfoSection state={state} />),
    },
    {
      id: "settings",
      title: tabIcons.settings as unknown as string,
      content: tabContent(<AdvancedSection state={state} run={run} />),
    },
  ];

  const handleFocusCapture = (event: FocusEvent<HTMLDivElement>) => {
    const focusedElement = event.target as HTMLElement | null;
    setContentFocused(!focusedElement?.closest?.('[role="tab"]'));
  };

  return (
    <div
      className={`a8power-tabs${contentFocused ? " a8power-tabs--content-focused" : ""}`}
      style={{ height: PANEL_HEIGHT, width: "300px", position: "fixed", marginTop: "-12px", overflow: "hidden" }}
      onFocusCapture={handleFocusCapture}
    >
      <style>{tabStyles}</style>
      <Tabs activeTab={tab} onShowTab={setTab} tabs={tabs} />
    </div>
  );
}

function TitleView() {
  const [version, setVersion] = useState<string | null>(null);
  useEffect(() => {
    getVersion().then(setVersion).catch(() => setVersion(null));
  }, []);
  return (
    <div className={staticClasses.Title}>
      A8Power
      {version && <span style={{ fontSize: "0.7em", opacity: 0.6, marginLeft: 6 }}>v{version}</span>}
    </div>
  );
}

function gameName(appid: number): string | null {
  return appStore.GetAppOverviewByAppID(appid)?.display_name ?? null;
}

async function reportGame(appid: number | null, name: string | null) {
  const res = await setActiveGame(appid === null ? null : String(appid), name);
  if (!res.ok) notify(res.error, false);
  else if (res.mode_changed && res.mode) {
    const where = res.profile_key === "default" ? "default profile" : (name ?? "game profile");
    notify(`${res.mode[0].toUpperCase()}${res.mode.slice(1)} mode (${where})`);
  }
}

export default definePlugin(() => {
  let current: number | null = null;
  const running = SteamUIStore.MainRunningAppID;
  if (running) {
    current = running;
    reportGame(running, gameName(running));
  }
  const reg = SteamClient.GameSessions.RegisterForAppLifetimeNotifications((n) => {
    if (n.bRunning) {
      current = n.unAppID;
      reportGame(n.unAppID, gameName(n.unAppID));
    } else if (current === n.unAppID) {
      current = null;
      reportGame(null, null);
    }
  });

  return {
    name: "A8Power",
    titleView: <TitleView />,
    content: <Content />,
    icon: <ClawIcon />,
    onDismount() {
      reg.unregister();
    },
  };
});
