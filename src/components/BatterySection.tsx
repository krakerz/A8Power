import {
  ButtonItem,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  SingleDropdownOption,
} from "@decky/ui";
import { cancelFullOnce, chargeFullOnce, ClawState, setChargeLimit } from "../api";
import { Run } from "../useClawState";

// 80–100 % in 5 % steps; 100 = no limit.
const LIMITS = [100, 95, 90, 85, 80];

function limitOptions(current: number): SingleDropdownOption[] {
  const values = LIMITS.includes(current) ? LIMITS : [...LIMITS, current].sort((x, y) => y - x);
  return values.map((v) => ({ data: v, label: v === 100 ? "Off (100 %)" : `${v} %` }));
}

function formatDuration(seconds: number | null): string | null {
  if (seconds === null) return null;
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return h > 0 ? `${h} h ${m} min` : `${m} min`;
}

export function BatterySection({ state, run }: { state: ClawState; run: Run }) {
  const b = state.battery;
  const limit = b.saved_limit ?? b.limit ?? 100;

  const remaining = formatDuration(b.seconds_remaining);
  const rows: [string, string][] = [];
  if (b.health_pct !== null) rows.push(["Health", `${b.health_pct} %`]);
  if (b.capacity !== null) rows.push(["Level", `${b.capacity} %`]);
  if (b.charge_now_mah !== null && b.charge_full_mah !== null) {
    rows.push(["Charge", `${b.charge_now_mah} / ${b.charge_full_mah} mAh`]);
  }
  if (b.charge_design_mah !== null) {
    rows.push(["Design capacity", `${b.charge_design_mah} mAh`]);
  }
  if (b.watts !== null) rows.push(["Power", `${b.watts > 0 ? "+" : ""}${b.watts} W`]);
  if (b.voltage !== null) rows.push(["Voltage", `${b.voltage} V`]);
  if (b.status) rows.push(["Status", b.status]);
  if (remaining) rows.push([b.status === "Charging" ? "Time to full" : "Time left", remaining]);
  if (b.cycles !== null) rows.push(["Cycles", String(b.cycles)]);
  if (b.temp_c !== null) rows.push(["Temperature", `${b.temp_c} °C`]);

  return (
    <>
      <PanelSection title="Charging">
        <PanelSectionRow>
          <DropdownItem
            layout="below"
            label="Charge limit"
            description="Enforced while awake or in sleep; the EC may charge to 100 % while powered off or hibernated."
            rgOptions={limitOptions(limit)}
            selectedOption={limit}
            onChange={(opt) => run(() => setChargeLimit(opt.data as number))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          {b.full_once_pending ? (
            <ButtonItem layout="below" onClick={() => run(() => cancelFullOnce())}>
              Cancel full charge
            </ButtonItem>
          ) : (
            <ButtonItem layout="below" onClick={() => run(() => chargeFullOnce())}>
              Charge to 100 % once
            </ButtonItem>
          )}
        </PanelSectionRow>
      </PanelSection>

      {rows.length > 0 && (
        <PanelSection title="Health">
          {rows.map(([k, v]) => (
            <PanelSectionRow key={k}>
              <Field label={k} childrenContainerWidth="min">
                <span
                  style={{
                    display: "inline-block",
                    maxWidth: 160,
                    textAlign: "right",
                    whiteSpace: "normal",
                    overflowWrap: "anywhere",
                  }}
                >
                  {v}
                </span>
              </Field>
            </PanelSectionRow>
          ))}
        </PanelSection>
      )}
    </>
  );
}
