import { DialogButton, Field, Focusable, PanelSection, PanelSectionRow } from "@decky/ui";
import { ClawState, FanCurve, FanProfile, setFanProfile } from "../api";
import { Run } from "../useClawState";

const TEMP_MIN = 30;
const TEMP_MAX = 95;

const PROFILES: { id: FanProfile; label: string; description: string }[] = [
  { id: "default", label: "Default", description: "Firmware's own curve" },
  { id: "quiet", label: "Quiet", description: "Preset curve" },
  { id: "cool", label: "Cool", description: "Preset curve" },
];

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export function FanCurveChart({
  curve,
  factory,
  isPreset,
  liveTemp,
  liveDuty,
}: {
  curve: FanCurve;
  factory: FanCurve;
  isPreset: boolean;
  liveTemp: number | null;
  liveDuty: number | null;
}) {
  const width = 300;
  const height = 90;
  const padL = 28;
  const padR = 10;
  const padT = 8;
  const padB = 16;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const xOf = (t: number) =>
    padL + ((clamp(t, TEMP_MIN, TEMP_MAX) - TEMP_MIN) / (TEMP_MAX - TEMP_MIN)) * plotW;
  const yOf = (d: number) => padT + (1 - clamp(d, 0, 100) / 100) * plotH;

  const stepPath = (c: FanCurve): string => {
    const pts: string[] = [`M ${xOf(TEMP_MIN).toFixed(1)} ${yOf(c.duty[0]).toFixed(1)}`];
    for (let i = 0; i < c.temps.length; i++) {
      const x = xOf(c.temps[i]).toFixed(1);
      pts.push(`L ${x} ${yOf(c.duty[i]).toFixed(1)}`);
      pts.push(`L ${x} ${yOf(c.duty[i + 1]).toFixed(1)}`);
    }
    pts.push(`L ${xOf(TEMP_MAX).toFixed(1)} ${yOf(c.duty[c.duty.length - 1]).toFixed(1)}`);
    return pts.join(" ");
  };

  const activeCurve = curve;
  const activeLine = stepPath(activeCurve);
  const activeArea = `${activeLine} L ${xOf(TEMP_MAX).toFixed(1)} ${yOf(0).toFixed(1)} L ${xOf(TEMP_MIN).toFixed(1)} ${yOf(0).toFixed(1)} Z`;

  const hasLive = liveTemp !== null && liveDuty !== null;
  const activeColor = isPreset ? "#1a9fff" : "currentColor";

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      width="100%"
      height={height}
      style={{ display: "block", width: "100%", height, color: "inherit", overflow: "visible" }}
      aria-label="Fan curve chart"
    >
      {[0, 50, 100].map((d) => {
        const y = yOf(d);
        return (
          <g key={d}>
            <line
              x1={padL}
              y1={y}
              x2={width - padR}
              y2={y}
              stroke="currentColor"
              strokeOpacity={0.14}
              strokeWidth={1}
            />
            <text
              x={padL - 4}
              y={y + 3}
              textAnchor="end"
              fontSize={9}
              fill="currentColor"
              fillOpacity={0.55}
            >
              {d}%
            </text>
          </g>
        );
      })}

      {[30, 50, 70, 95].map((t) => {
        const x = xOf(t);
        return (
          <g key={t}>
            <line
              x1={x}
              y1={padT}
              x2={x}
              y2={height - padB}
              stroke="currentColor"
              strokeOpacity={0.1}
              strokeWidth={1}
            />
            <text
              x={x}
              y={height - 3}
              textAnchor="middle"
              fontSize={9}
              fill="currentColor"
              fillOpacity={0.55}
            >
              {t}°
            </text>
          </g>
        );
      })}

      {isPreset && (
        <path
          d={stepPath(factory)}
          fill="none"
          stroke="currentColor"
          strokeOpacity={0.35}
          strokeWidth={1.5}
          strokeDasharray="4 3"
        />
      )}

      <path d={activeArea} fill={activeColor} fillOpacity={isPreset ? 0.14 : 0.08} />
      <path
        d={activeLine}
        fill="none"
        stroke={activeColor}
        strokeOpacity={isPreset ? 1 : 0.85}
        strokeWidth={2}
        strokeLinejoin="round"
      />

      {hasLive && (
        <g>
          <circle cx={xOf(liveTemp)} cy={yOf(liveDuty)} r={5} fill="#1a9fff" fillOpacity={0.3} />
          <circle
            cx={xOf(liveTemp)}
            cy={yOf(liveDuty)}
            r={3}
            fill="#1a9fff"
            stroke="#ffffff"
            strokeWidth={1}
          />
        </g>
      )}
    </svg>
  );
}

export function FanSection({ state, run }: { state: ClawState; run: Run }) {
  const fan = state.fan;

  if (!fan.available) {
    return (
      <PanelSection title="Fan">
        <PanelSectionRow>
          <Field
            label="Fan control unavailable"
            description={fan.reason ? <span style={{ overflowWrap: "anywhere" }}>{fan.reason}</span> : undefined}
          />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const liveSummaryParts: string[] = [];
  if (fan.live.cpu_temp !== null) liveSummaryParts.push(`${Math.round(fan.live.cpu_temp)} °C`);
  if (fan.live.duty_pct !== null) liveSummaryParts.push(`${Math.round(fan.live.duty_pct)} %`);
  const rpms = fan.live.rpm.filter((r): r is number => r !== null);

  return (
    <PanelSection title="Fan">
      {liveSummaryParts.length > 0 && (
        <PanelSectionRow>
          <Field label="Live" childrenContainerWidth="min">
            <span style={{ whiteSpace: "nowrap" }}>{liveSummaryParts.join(" · ")}</span>
          </Field>
        </PanelSectionRow>
      )}

      {rpms.length > 0 && (
        <PanelSectionRow>
          <Field label={rpms.length > 1 ? "Fans" : "Fan"} childrenContainerWidth="min">
            <span style={{ whiteSpace: "nowrap" }}>{`${rpms.join(" / ")} rpm`}</span>
          </Field>
        </PanelSectionRow>
      )}

      <PanelSectionRow>
        <Focusable
          flow-children="horizontal"
          style={{
            display: "flex",
            gap: 6,
            width: "100%",
            minWidth: 0,
            boxSizing: "border-box",
            padding: "6px 0",
          }}
        >
          {PROFILES.map(({ id, label }) => {
            const active = fan.profile === id;
            return (
              <DialogButton
                key={id}
                onClick={() => run(() => setFanProfile(id))}
                style={{
                  flex: 1,
                  minWidth: 0,
                  padding: "6px 4px",
                  fontSize: 12,
                  boxSizing: "border-box",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  boxShadow: active ? "inset 0 0 0 2px #1a9fff" : undefined,
                  backgroundColor: active ? "rgba(26, 159, 255, 0.22)" : undefined,
                }}
              >
                {label}
              </DialogButton>
            );
          })}
        </Focusable>
      </PanelSectionRow>

      <PanelSectionRow>
        <div style={{ fontSize: 12, opacity: 0.6, paddingBottom: 4 }}>
          {PROFILES.find((p) => p.id === fan.profile)?.description}
        </div>
      </PanelSectionRow>

      <PanelSectionRow>
        <div style={{ width: "100%", padding: "4px 0" }}>
          <FanCurveChart
            curve={fan.active_curve}
            factory={fan.factory}
            isPreset={fan.profile !== "default"}
            liveTemp={fan.live.cpu_temp}
            liveDuty={fan.live.duty_pct}
          />
        </div>
      </PanelSectionRow>

      <PanelSectionRow>
        <div style={{ fontSize: 12, opacity: 0.6, paddingBottom: 4 }}>
          The firmware caps fan speed by temperature, so presets only change how fast the fans run below that cap.
        </div>
      </PanelSectionRow>
    </PanelSection>
  );
}
