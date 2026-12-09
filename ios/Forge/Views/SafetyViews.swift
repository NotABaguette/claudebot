import SwiftUI
import ForgeCore

/// Settings → Safety: spend caps, how many runs at once, the kill switch and the audit log.
struct SafetySection: View {
    @Environment(AppModel.self) private var model
    let halted: Bool
    var changed: () async -> Void
    @State private var spend: SpendStatus?
    @State private var daily = 20.0
    @State private var hourly = 5.0
    @State private var maxRuns = 3
    @State private var confirmStop = false
    @State private var busy = false
    @State private var auditFile: URL?

    var body: some View {
        Section {
            if let spend {
                LabeledContent("Last hour", value: spend.hourLine)
                LabeledContent("Last 24 hours", value: spend.dayLine)
                if let sub = spend.subscriptionDayUsd, sub > 0 {
                    LabeledContent("On your subscription (24 h)", value: "\(SpendStatus.money(sub)) at API prices")
                }
                if let blocked = spend.blocked {
                    Label(blocked, systemImage: "exclamationmark.octagon").font(.callout).foregroundStyle(.orange)
                }
            }
            Stepper(value: $daily, in: 0...1000, step: 5) {
                LabeledContent("Daily cap", value: daily == 0 ? "None" : SpendStatus.money(daily))
            }
            Stepper(value: $hourly, in: 0...500, step: 1) {
                LabeledContent("Hourly cap", value: hourly == 0 ? "None" : SpendStatus.money(hourly))
            }
            Stepper(value: $maxRuns, in: 1...20) {
                LabeledContent("Runs at once", value: "\(maxRuns)")
            }
            Button {
                Task { await saveLimits() }
            } label: {
                HStack { Text("Save limits"); Spacer(); if busy { ProgressView() } }
            }
            .disabled(busy || spend == nil || (spend!.limits == SpendLimits(dailyUsd: daily, hourlyUsd: hourly, maxConcurrentRuns: maxRuns)))

            if halted {
                Button("Resume background work") { Task { await resume() } }
            } else {
                Button("Stop everything", role: .destructive) { confirmStop = true }
            }
            if let auditFile {
                ShareLink(item: auditFile) { Label("Share audit log", systemImage: "square.and.arrow.up") }
            } else {
                Button("Export audit log") { Task { await exportAudit() } }
            }
        } header: {
            Text("Safety")
        } footer: {
            Text(halted
                 ? "Everything is stopped. Schedules, triggers and new background work wait until you resume."
                 : "Caps cover every model call: chat, background runs, loops, the Coach. When one is reached, running work stops and the rest waits. Extra runs wait in a queue; yours start before scheduled ones.")
        }
        .confirmationDialog("Stop everything?", isPresented: $confirmStop, titleVisibility: .visible) {
            Button("Stop everything", role: .destructive) { Task { await stopAll() } }
        } message: {
            Text("Stops every background run and loop, running or queued, and pauses schedules and triggers until you resume. Chat still works.")
        }
        .task { await load() }
    }

    private func load() async {
        guard let client = model.client else { return }
        do {
            let s = try await client.spend()
            spend = s
            daily = s.limits.dailyUsd
            hourly = s.limits.hourlyUsd
            maxRuns = s.limits.maxConcurrentRuns
        } catch { model.show(error) }
    }

    private func saveLimits() async {
        guard let client = model.client else { return }
        busy = true
        defer { busy = false }
        do {
            spend = try await client.setLimits(SpendLimits(dailyUsd: daily, hourlyUsd: hourly, maxConcurrentRuns: maxRuns))
            model.banner = "Limits saved."
        } catch { model.show(error) }
    }

    private func stopAll() async {
        guard let client = model.client else { return }
        do {
            let n = try await client.stopAll()
            model.banner = n == 0 ? "Stopped. Nothing was running." : "Stopped \(n) run\(n == 1 ? "" : "s")."
            await changed()
        } catch { model.show(error) }
    }

    private func resume() async {
        guard let client = model.client else { return }
        do {
            try await client.resumeAll()
            model.banner = "Resumed."
            await changed()
        } catch { model.show(error) }
    }

    private func exportAudit() async {
        guard let client = model.client else { return }
        do {
            let data = try await client.auditCSV()
            let url = FileManager.default.temporaryDirectory.appendingPathComponent("forge-audit.csv")
            try data.write(to: url, options: .atomic)
            auditFile = url
        } catch { model.show(error) }
    }
}
