import { useQuickAccessVisible } from "@decky/api";
import { Field, PanelSection, PanelSectionRow } from "@decky/ui";
import { useCallback, useEffect, useState } from "react";
import { ClawState, getInfo, Info } from "../api";

const INFO_POLL_MS = 2000;

const EPP_LABELS: Record<string, string> = {
  performance: "Performance",
  balance_performance: "Balance perf.",
  balance_power: "Balance power",
  power: "Power saving",
};

function InfoRows({ title, rows }: { title: string; rows: [string, string][] }) {
  if (rows.length === 0) return null;
  return (
    <PanelSection title={title}>
      {rows.map(([label, value]) => (
        <PanelSectionRow key={label}>
          <Field label={label} childrenContainerWidth="min">
            {/* a long value wraps inside the row instead of running past the panel edge */}
            <span
              style={{
                display: "block",
                maxWidth: "14em",
                textAlign: "right",
                whiteSpace: value.length <= 18 ? "nowrap" : undefined,
                overflowWrap: "anywhere",
              }}
            >
              {value}
            </span>
          </Field>
        </PanelSectionRow>
      ))}
    </PanelSection>
  );
}

export function InfoSection({ state }: { state: ClawState }) {
  const [info, setInfo] = useState<Info | null>(null);
  const [error, setError] = useState<string | null>(null);
  const visible = useQuickAccessVisible();

  const refresh = useCallback(async () => {
    try {
      const res = await getInfo();
      if (res.ok) {
        setInfo(res);
        setError(null);
      } else {
        setError(res.error);
      }
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    if (!visible) return;
    refresh();
    const id = setInterval(refresh, INFO_POLL_MS);
    return () => clearInterval(id);
  }, [visible, refresh]);

  if (!info) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <Field label={error ? "Error" : "Loading..."} description={error ?? undefined} />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const temps: [string, string][] = [];
  if (info.cpu_temp !== null) temps.push(["CPU", `${info.cpu_temp} °C`]);
  if (info.gpu_temp !== null) temps.push(["GPU", `${info.gpu_temp} °C`]);
  if (info.nvme_temp !== null) temps.push(["NVMe", `${info.nvme_temp} °C`]);
  if (info.wifi_temp !== null) temps.push(["Wi-Fi", `${info.wifi_temp} °C`]);
  info.acpi_temps.forEach((t, i) => {
    temps.push([info.acpi_temps.length === 1 ? "ACPI" : `ACPI ${i + 1}`, `${t} °C`]);
  });

  const powerClocks: [string, string][] = [];
  if (info.cpu_clock_mhz !== null) {
    powerClocks.push(["CPU clock", `${info.cpu_clock_mhz[0]} / ${info.cpu_clock_mhz[1]} MHz`]);
  }
  if (info.gpu_clock_mhz !== null) powerClocks.push(["GPU clock", `${info.gpu_clock_mhz} MHz`]);
  if (info.cpu_power !== null) powerClocks.push(["CPU power", `${info.cpu_power} W`]);
  if (info.gpu_power !== null) powerClocks.push(["Package power", `${info.gpu_power} W`]);
  if (state.battery.watts !== null) {
    const w = state.battery.watts;
    powerClocks.push(["Battery", `${w > 0 ? "+" : ""}${w} W`]);
  }

  const fans: [string, string][] = info.fans.map((rpm, i) => [`Fan ${i + 1}`, `${rpm} rpm`]);

  const system: [string, string][] = [];
  if (info.platform_profile !== null) system.push(["Platform profile", info.platform_profile]);
  if (info.epp !== null) system.push(["EPP", EPP_LABELS[info.epp] ?? info.epp]);

  const hasAny = temps.length + powerClocks.length + fans.length + system.length > 0;

  return (
    <>
      {error && (
        <PanelSection>
          <PanelSectionRow>
            <Field label="Error" description={error} />
          </PanelSectionRow>
        </PanelSection>
      )}
      {!hasAny && !error && (
        <PanelSection>
          <PanelSectionRow>
            <Field label="No sensor data available" />
          </PanelSectionRow>
        </PanelSection>
      )}
      <InfoRows title="Temperatures" rows={temps} />
      <InfoRows title="Power & clocks" rows={powerClocks} />
      <InfoRows title="Fans" rows={fans} />
      <InfoRows title="System" rows={system} />
    </>
  );
}
