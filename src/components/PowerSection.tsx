import {
  ButtonItem,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  SingleDropdownOption,
  SliderField,
  ToggleField,
} from "@decky/ui";
import { ChevronDown, ChevronUp } from "lucide-react";
import {
  ClawState,
  deleteGameProfile,
  EppValue,
  GpuSetting,
  Mode,
  resetAcProfile,
  setCpuGpu,
  setCustom,
  setEpp,
  setMode,
  setSetting,
} from "../api";
import { Run, useDebouncedValue } from "../useClawState";
import { FanSection } from "./FanSection";

const EPP_LABELS: Record<EppValue, string> = {
  performance: "Performance",
  balance_performance: "Balance performance",
  balance_power: "Balance power",
  power: "Power saving",
};

const MODES: { id: Mode; label: string }[] = [
  { id: "eco", label: "Eco" },
  { id: "balanced", label: "Balanced" },
  { id: "performance", label: "Performance" },
  { id: "custom", label: "Custom" },
];

function LimitSlider(props: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  suffix?: string;
  disabled?: boolean;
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
        valueSuffix={props.suffix ?? " W"}
        disabled={props.disabled}
        onChange={change}
      />
    </PanelSectionRow>
  );
}

const MHZ_STEP = 100;

function GpuClock({ state, run }: { state: ClawState; run: Run }) {
  const cg = state.cpu_gpu;
  const locked = !!state.locked_by;
  const [lo, hi] = cg.gpu_range ?? [0, 0];
  const saved = cg.profile.gpu;
  const isRange = saved.mode === "range";
  // Defaults to the full range, or what is currently set when the GPU is already in manual.
  const min = saved.min ?? cg.gpu_sclk?.[0] ?? lo;
  const max = saved.max ?? cg.gpu_sclk?.[1] ?? hi;
  const push = (next: GpuSetting) => run(() => setCpuGpu("gpu", next));
  return (
    <>
      <PanelSectionRow>
        <DropdownItem
          label="GPU clock"
          disabled={locked}
          rgOptions={[
            { data: "auto", label: "Auto" },
            { data: "range", label: "Range" },
          ]}
          selectedOption={saved.mode}
          onChange={(opt) =>
            push(opt.data === "range" ? { mode: "range", min, max } : { mode: "auto", min: null, max: null })
          }
        />
      </PanelSectionRow>
      {isRange && (
        <>
          <LimitSlider
            label="GPU min"
            value={min}
            min={lo}
            max={hi}
            step={MHZ_STEP}
            suffix=" MHz"
            disabled={locked}
            onPush={(v) => push({ mode: "range", min: v, max: Math.max(v, max) })}
          />
          <LimitSlider
            label="GPU max"
            value={max}
            min={lo}
            max={hi}
            step={MHZ_STEP}
            suffix=" MHz"
            disabled={locked}
            onPush={(v) => push({ mode: "range", min: Math.min(v, min), max: v })}
          />
        </>
      )}
    </>
  );
}

export function PowerSection({ state, run }: { state: ClawState; run: Run }) {
  const locked = state.locked_by;
  const game = state.active_game;
  const isGameProfile = state.per_game_profiles && !!game && state.active_profile_key !== "default";
  const profileName = isGameProfile
    ? (game.name ?? game.appid)
    : state.per_game_profiles && game
      ? `Default (no profile for ${game.name ?? game.appid} yet)`
      : "Default";
  const source = state.active_power_source === "ac" ? "Plugged in" : "Battery";
  const editingLabel = state.ac_profiles ? `${profileName} · ${source}` : profileName;
  const [pl1Min, pl1Max] = state.bounds.pl1;
  const custom = state.custom;
  const push = (pl1: number, pl2: number | null, pl3: number | null) =>
    run(() => setCustom(pl1, pl2, pl3));

  const modeOptions: SingleDropdownOption[] = MODES.filter(
    ({ id }) => !locked || (id !== "performance" && id !== "custom"),
  ).map(({ id, label }) => ({ data: id, label }));

  const currentModeLabel = MODES.find((m) => m.id === state.mode)?.label ?? "Select mode";

  return (
    <>
      <PanelSection title="Profile">
        <PanelSectionRow>
          <ToggleField
            label="Per-game profile"
            checked={state.per_game_profiles}
            onChange={(v) => run(() => setSetting("per_game_profiles", v))}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <Field label="Editing" description={editingLabel} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Separate AC profile"
            checked={state.ac_profiles}
            onChange={(v) => run(() => setSetting("ac_profiles", v))}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Power">
        {locked && (
          <PanelSectionRow>
            <Field label={`Locked: ${locked} is managing TDP`} />
          </PanelSectionRow>
        )}
        {state.notice && (
          <PanelSectionRow>
            <Field label="Notice" description={state.notice} />
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <DropdownItem
            label="Mode"
            rgOptions={modeOptions}
            selectedOption={state.mode}
            strDefaultLabel={currentModeLabel}
            onChange={(opt) => {
              const id = opt.data as Mode;
              const label = MODES.find((m) => m.id === id)?.label ?? id;
              run(() => setMode(id), `${label} mode applied`);
            }}
          />
        </PanelSectionRow>
        {state.epp.supported && state.mode && (
          <PanelSectionRow>
            <DropdownItem
              label="CPU energy preference"
              description="How eagerly the CPU raises its clocks within the power limit. Saved per mode."
              layout="below"
              rgOptions={[
                { data: "auto", label: `Auto (${state.epp.auto_value ? EPP_LABELS[state.epp.auto_value] : "follows the mode"})` },
                ...state.epp.choices.map((c) => ({ data: c, label: EPP_LABELS[c] })),
              ]}
              selectedOption={state.epp.overrides[state.mode] ?? "auto"}
              onChange={(opt) => {
                const mode = state.mode as Mode;
                run(() => setEpp(mode, opt.data === "auto" ? null : (opt.data as EppValue)));
              }}
            />
          </PanelSectionRow>
        )}
        {state.mode === "custom" && (
          <>
            <LimitSlider
              label="TDP (PL1)"
              value={custom.pl1}
              min={pl1Min}
              max={pl1Max}
              onPush={(v) => push(v, state.advanced ? custom.pl2 : null, state.advanced ? custom.pl3 : null)}
            />
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                bottomSeparator={state.advanced ? "none" : "standard"}
                onClick={() => run(() => setSetting("advanced", !state.advanced))}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    width: "100%",
                  }}
                >
                  <span>Advanced limits</span>
                  {state.advanced ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
                </div>
              </ButtonItem>
            </PanelSectionRow>
            {state.advanced && (
              <>
                <LimitSlider
                  label="Slow limit (PL2)"
                  value={state.targets.pl2}
                  min={state.bounds.pl2[0]}
                  max={state.bounds.pl2[1]}
                  onPush={(v) => push(custom.pl1, v, custom.pl3)}
                />
                <LimitSlider
                  label="Fast limit (PL3)"
                  value={state.targets.pl3}
                  min={state.bounds.pl3[0]}
                  max={state.bounds.pl3[1]}
                  onPush={(v) => push(custom.pl1, custom.pl2, v)}
                />
              </>
            )}
          </>
        )}
      </PanelSection>

      {(state.cpu_gpu.boost_available ||
        state.cpu_gpu.smt_available ||
        (state.experimental_controls && state.cpu_gpu.cores_available) ||
        state.cpu_gpu.freq_available ||
        state.cpu_gpu.gpu_available) && (
        <PanelSection title="CPU / GPU">
          {state.cpu_gpu.boost_available && (
            <PanelSectionRow>
              <ToggleField
                label="CPU boost"
                disabled={!!locked}
                checked={state.cpu_gpu.profile.cpu_boost ?? state.cpu_gpu.boost ?? true}
                onChange={(v) => run(() => setCpuGpu("cpu_boost", v))}
              />
            </PanelSectionRow>
          )}
          {state.cpu_gpu.smt_available && (
            <PanelSectionRow>
              <ToggleField
                label="SMT"
                disabled={!!locked}
                checked={state.cpu_gpu.profile.smt ?? state.cpu_gpu.smt ?? true}
                onChange={(v) => run(() => setCpuGpu("smt", v))}
              />
            </PanelSectionRow>
          )}
          {state.experimental_controls && state.cpu_gpu.cores_available && state.cpu_gpu.cores_total && (
            <PanelSectionRow>
              <DropdownItem
                layout="below"
                label="Active CPU cores"
                description="Park extra cores to give the GPU more power headroom at low TDP"
                disabled={!!locked}
                rgOptions={[
                  { data: "all", label: `All (${state.cpu_gpu.cores_total} cores)` },
                  ...Array.from({ length: state.cpu_gpu.cores_total - 2 }, (_, i) => {
                    const n = state.cpu_gpu.cores_total! - 1 - i;
                    return { data: n, label: `${n} cores` };
                  }),
                ]}
                selectedOption={state.cpu_gpu.profile.cpu_cores ?? "all"}
                onChange={(opt) =>
                  run(() => setCpuGpu("cpu_cores", opt.data === "all" ? null : Number(opt.data)))
                }
              />
            </PanelSectionRow>
          )}
          {state.cpu_gpu.freq_available && state.cpu_gpu.cpu_freq_range && (
            <>
              <PanelSectionRow>
                <ToggleField
                  label="CPU frequency limit"
                  disabled={!!locked}
                  checked={state.cpu_gpu.profile.cpu_max_mhz !== null}
                  onChange={(on) => {
                    const [lo, hi] = state.cpu_gpu.cpu_freq_range!;
                    const target = Math.round(Math.min(hi, Math.max(lo, 2800)) / MHZ_STEP) * MHZ_STEP;
                    run(() => setCpuGpu("cpu_max_mhz", on ? target : null));
                  }}
                />
              </PanelSectionRow>
              {state.cpu_gpu.profile.cpu_max_mhz !== null && (
                <LimitSlider
                  label="Max CPU frequency"
                  value={state.cpu_gpu.profile.cpu_max_mhz}
                  min={state.cpu_gpu.cpu_freq_range[0]}
                  max={state.cpu_gpu.cpu_freq_range[1]}
                  step={MHZ_STEP}
                  suffix=" MHz"
                  disabled={!!locked}
                  onPush={(v) => run(() => setCpuGpu("cpu_max_mhz", v))}
                />
              )}
            </>
          )}
          {state.cpu_gpu.gpu_available && <GpuClock state={state} run={run} />}
        </PanelSection>
      )}

      <FanSection state={state} run={run} />

      {((state.ac_profiles && state.ac_online && state.has_ac_profile) || (isGameProfile && game)) && (
        <PanelSection>
        {state.ac_profiles && state.ac_online && state.has_ac_profile && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => run(() => resetAcProfile())}>
              Reset plugged-in profile
            </ButtonItem>
          </PanelSectionRow>
        )}
        {isGameProfile && game && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => run(() => deleteGameProfile(game.appid))}>
              Reset to default
            </ButtonItem>
          </PanelSectionRow>
        )}
        </PanelSection>
      )}
    </>
  );
}
