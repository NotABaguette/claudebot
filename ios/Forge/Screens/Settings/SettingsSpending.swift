import SwiftUI
import ForgeCore

// Settings → Spending and safety: today's and this hour's spend against the caps, the caps themselves (saved from
// the toolbar once changed), and the kill switch.

struct SettingsSpendingPage: View {
    @Environment(AppModel.self) private var app
    let data: SettingsData
    @State private var daily = ""
    @State private var hourly = ""
    @State private var runs = ""
    /// The caps the fields were filled from; the fields are "dirty" when they differ.
    @State private var saved: SpendLimits?
    @FocusState private var field: CapField?

    private enum CapField: Hashable { case daily, hourly, runs }

    private var health: Health? { data.health.value }

    var body: some View {
        Form {
            if health?.halted == true {
                SettingsHaltedSection(data: data)
            }
            spendSection
            capsSection
            if health?.halted != true {
                Section {
                    SettingsStopButton(data: data)
                } footer: {
                    Text("Stops every run and loop, empties the queue and pauses all schedules until you resume.")
                }
            }
        }
        .navigationTitle("Spending and safety")
        .navigationBarTitleDisplayMode(.inline)
        .scrollDismissesKeyboard(.interactively)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                ActButton { try await save() } label: { Text("Save").bold() }
                    .disabled(!dirty)
            }
            ToolbarItemGroup(placement: .keyboard) {
                Spacer()
                Button("Done") { field = nil }
            }
        }
        .refreshable { await data.loadHealth(app) }
        .onAppear { fill(health?.spend?.limits) }
        .onChange(of: health?.spend?.limits) { _, limits in
            // a reload keeps what you typed, like the web form
            if !dirty { fill(limits) }
        }
        .motion(Motion.smooth, value: health?.halted)
    }

    // MARK: Spend

    @ViewBuilder
    private var spendSection: some View {
        Section {
            if let s = health?.spend {
                if let why = s.blocked {
                    Label {
                        Text(verbatim: "Spend cap reached: \(why)")
                    } icon: {
                        Image(systemName: "exclamationmark.triangle.fill")
                    }
                    .font(.subheadline)
                    .foregroundStyle(Color.bad)
                    .listRowBackground(Color.badSoft)
                }
                SpendMeter(title: "Today", spent: s.dayUsd, cap: s.limits.dailyUsd, fraction: s.dayFraction)
                SpendMeter(title: "This hour", spent: s.hourUsd, cap: s.limits.hourlyUsd, fraction: s.hourFraction)
            } else if health != nil {
                Text("This server doesn't report its spend.").foregroundStyle(.secondary)
            } else {
                SpendMeter(title: "Today", spent: 1.2, cap: 20, fraction: 0.06).skeleton()
                SettingsPending(remote: data.health, sample: "This hour $0.20 of $5.00")
            }
        } header: {
            Text("Spend")
        } footer: {
            if let sub = health?.spend?.subscriptionDayUsd, sub > 0 {
                Text(verbatim: "Work on your Claude plan today, about \(Format.usd(sub)), isn't counted against the caps.")
            }
        }
    }

    // MARK: Caps

    private var capsSection: some View {
        Section {
            capField("Daily cap", text: $daily, field: .daily, decimals: true)
            capField("Hourly cap", text: $hourly, field: .hourly, decimals: true)
            capField("Runs at once", text: $runs, field: .runs, decimals: false)
        } header: {
            Text("Caps")
        } footer: {
            Text("In US dollars; 0 means no cap. When a cap is reached, bots stop calling the model until the day or hour turns over.")
        }
        .disabled(health?.spend == nil)
    }

    private func capField(_ label: String, text: Binding<String>, field f: CapField, decimals: Bool) -> some View {
        LabeledContent(label) {
            HStack(spacing: Space.xxs) {
                if decimals { Text("$").foregroundStyle(.secondary) }
                TextField("0", text: text)
                    .keyboardType(decimals ? .decimalPad : .numberPad)
                    .multilineTextAlignment(.trailing)
                    .monospacedDigit()
                    .focused($field, equals: f)
                    .frame(minWidth: 60, maxWidth: 120)
            }
        }
    }

    private var dirty: Bool {
        guard let saved else { return false }
        return daily != SettingsNumber.text(saved.dailyUsd)
            || hourly != SettingsNumber.text(saved.hourlyUsd)
            || runs != String(saved.maxConcurrentRuns)
    }

    private func fill(_ limits: SpendLimits?) {
        guard let limits else { return }
        saved = limits
        daily = SettingsNumber.text(limits.dailyUsd)
        hourly = SettingsNumber.text(limits.hourlyUsd)
        runs = String(limits.maxConcurrentRuns)
    }

    private func save() async throws {
        let dailyUsd = try SettingsNumber.parse(daily, "Daily cap")
        let hourlyUsd = try SettingsNumber.parse(hourly, "Hourly cap")
        let concurrent = try SettingsNumber.parse(runs, "Runs at once")
        let limits = SpendLimits(dailyUsd: dailyUsd, hourlyUsd: hourlyUsd, maxConcurrentRuns: Int(min(concurrent, 1000)))
        try await app.api.setLimits(limits)
        field = nil
        app.show("Saved", kind: .success)
        saved = nil
        await data.loadHealth(app)
        fill(data.health.value?.spend?.limits ?? limits)
    }
}

/// "Today  $1.20 of $20.00" over a capacity gauge: ember, amber from 80%, red at the cap. The amount rolls when it
/// changes.
struct SpendMeter: View {
    let title: String
    let spent: Double
    let cap: Double
    let fraction: Double

    private var tint: Color {
        guard cap > 0 else { return .ember }
        return fraction >= 1 ? .bad : fraction >= 0.8 ? .warn : .ember
    }

    private var amount: String {
        cap > 0 ? "\(Format.usd(spent)) of \(Format.usd(cap))" : "\(Format.usd(spent)), no cap"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline) {
                    Text(title)
                    Spacer(minLength: Space.s)
                    amountText
                }
                VStack(alignment: .leading, spacing: Space.xxs) {
                    Text(title)
                    amountText
                }
            }
            Gauge(value: fraction) {
                Text(title)
            }
            .gaugeStyle(.accessoryLinearCapacity)
            .tint(tint)
            .labelsHidden()
            .accessibilityHidden(true)
        }
        .padding(.vertical, Space.xs)
        .motion(Motion.smooth, value: fraction)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(title)
        .accessibilityValue(cap > 0 ? "\(Format.usd(spent)) of \(Format.usd(cap)), \(Int((fraction * 100).rounded())) percent" : "\(Format.usd(spent)), no cap")
    }

    private var amountText: some View {
        Text(verbatim: amount)
            .font(.subheadline)
            .foregroundStyle(fraction >= 1 && cap > 0 ? Color.bad : Color.secondary)
            .monospacedDigit()
            .contentTransition(.numericText(value: spent))
    }
}
