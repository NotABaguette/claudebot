import SwiftUI
import UIKit
import ForgeCore

/// One background run, live (the web app's /runs/:id): its items as they stream in, a loop's goal and checklist,
/// Stop, a reply box while it works, and "How did it go?" once it's over.
struct RunScreen: View {
    @Environment(AppModel.self) private var app
    let runId: String

    /// The run, from the newest 50 (nil until read, or when it's older).
    @State private var run: RunDetail?
    /// The run list was read at least once.
    @State private var runChecked = false
    @State private var loopState: LoopState?
    @State private var timeline = RunTimeline()
    /// The stream dropped and is being tried again.
    @State private var reconnecting = false
    /// The stream ended with the run: everything is here.
    @State private var streamDone = false

    private var isLoop: Bool { RunFormat.isLoopId(runId) }
    private var active: Bool { run?.isActive ?? false }
    private var title: String {
        if let t = run?.title, !t.isEmpty { return t }
        return "Run"
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    header
                    items
                    if let run, !run.isActive {
                        RunOutcomeCard(run: run) { await refresh() }
                    }
                }
                .padding()
            }
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: timeline.count) {
                scrollToEnd(proxy)
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if active {
                RunReplyBar(runId: runId, isLoop: isLoop)
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { toolbarContent }
        .refreshable { await refresh() }
        .task(id: app.stamp(.runs)) { await poll() }
        .task { await follow() }
    }

    // MARK: parts

    @ToolbarContentBuilder
    private var toolbarContent: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            if active {
                ActButton("Stop", role: .destructive, confirm: "Stop this run?", confirmLabel: "Stop") {
                    try await app.api.stop(runId: runId)
                    await refresh()
                }
            }
        }
    }

    @ViewBuilder
    private var header: some View {
        if let run {
            HStack(spacing: 8) {
                StatusPill(status: run.status)
                Text(RunFormat.meta(run, reconnecting: reconnecting))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        if let loopState {
            RunLoopCard(runId: runId, state: loopState, runStatus: run?.status) { await refresh() }
        }
    }

    @ViewBuilder
    private var items: some View {
        if timeline.isEmpty {
            if !streamDone {
                HStack(spacing: 8) {
                    ProgressView()
                    Text("Waiting for the first step")
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 24)
            }
        } else {
            ForEach(timeline.events) { event in
                RunItemView(item: event.item, runId: runId)
            }
        }
    }

    private func scrollToEnd(_ proxy: ScrollViewProxy) {
        guard let last = timeline.events.last?.id else { return }
        withAnimation(.easeOut(duration: 0.2)) {
            proxy.scrollTo(last, anchor: .bottom)
        }
    }

    // MARK: loading

    /// The run and its loop, every 5 seconds (and at once when runs change).
    private func poll() async {
        while !Task.isCancelled {
            await refresh()
            try? await Task.sleep(for: .seconds(5))
        }
    }

    private func refresh() async {
        do {
            run = try await app.api.runDetail(id: runId)
            runChecked = true
        } catch {
            app.fail(error, quiet: true)
        }
        guard isLoop else { return }
        do {
            loopState = try await app.api.loop(runId: runId)
        } catch {
            app.fail(error, quiet: true)
        }
    }

    /// Follows GET /runs/:id/stream. The server replays every item on each connection (the timeline drops the ones
    /// it has) and closes the stream when the run ends; it's opened again while the run is still going, and when a
    /// finished loop is resumed.
    private func follow() async {
        while !Task.isCancelled {
            var endedCleanly = false
            do {
                for try await event in app.api.runEvents(runId: runId) {
                    reconnecting = false
                    timeline.add(event)
                }
                endedCleanly = true
            } catch let e as BackendError where e.status == 401 || e.status == 404 {
                app.fail(e, quiet: true)
                reconnecting = false
                streamDone = true
                return
            } catch {
                if Task.isCancelled { return }
            }
            if Task.isCancelled { return }
            if endedCleanly {
                reconnecting = false
                await refresh()
                if runChecked && !active {
                    streamDone = true
                    // over: wait until it runs again (a loop resumed), then follow it again
                    while !Task.isCancelled && !active {
                        try? await Task.sleep(for: .seconds(2))
                    }
                    if Task.isCancelled { return }
                    streamDone = false
                    continue
                }
            } else {
                reconnecting = true
            }
            try? await Task.sleep(for: .seconds(3))
        }
    }
}

// MARK: - Loop card

/// A loop's goal, progress against its caps, the Master's checklist, and Pause / Resume.
struct RunLoopCard: View {
    @Environment(AppModel.self) private var app
    let runId: String
    let state: LoopState
    let runStatus: String?
    let onChange: () async -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Image(systemName: "target")
                    .foregroundStyle(Color.ember)
                Text(state.goal)
                    .font(.headline)
            }
            Text(state.progressLine)
                .font(.footnote)
                .foregroundStyle(.secondary)
            if !state.checklist.isEmpty {
                checklist
            }
            buttons
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }

    private var checklist: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(state.checklist.enumerated()), id: \.offset) { pair in
                RunLoopCheckRow(check: pair.element)
            }
        }
        .padding(.top, 2)
    }

    @ViewBuilder
    private var buttons: some View {
        let pause = LoopFormat.canPause(state, runStatus: runStatus)
        let resume = LoopFormat.canResumeWithMoreLoops(state, runStatus: runStatus)
        if pause || resume {
            HStack(spacing: 10) {
                if pause {
                    ActButton("Pause") {
                        try await app.api.pauseLoop(runId: runId)
                        await onChange()
                    }
                    .buttonStyle(.bordered)
                }
                if resume {
                    ActButton("Resume (+3 loops)") {
                        try await app.api.resumeLoop(runId: runId, extraLoops: 3)
                        await onChange()
                    }
                    .buttonStyle(.bordered)
                }
            }
            .controlSize(.small)
        }
    }
}

/// A checklist item: done or not, and the Master's evidence (a tooltip on the web).
struct RunLoopCheckRow: View {
    let check: LoopCheck

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: check.done ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(check.done ? Color.ok : Color.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(check.item)
                    .font(.subheadline)
                if !check.evidence.isEmpty {
                    Text(check.evidence)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }
}

// MARK: - Finished: how did it go?

/// The user's verdict on a finished run, for the Coach.
struct RunOutcomeCard: View {
    @Environment(AppModel.self) private var app
    let run: RunDetail
    let onRated: () async -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("How did it go?")
                .font(.headline)
            HStack(spacing: 10) {
                verdictButton(.good, title: "Good result", icon: "hand.thumbsup", thanks: "Thanks")
                verdictButton(.bad, title: "Bad result", icon: "hand.thumbsdown", thanks: "Thanks. The Coach will look at what went wrong.")
            }
            .controlSize(.small)
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }

    @ViewBuilder
    private func verdictButton(_ verdict: RunVerdict, title: String, icon: String, thanks: String) -> some View {
        let button = ActButton(action: { try await rate(verdict, thanks: thanks) }) {
            Label(title, systemImage: icon)
        }
        if run.hasOutcome(verdict) {
            button.buttonStyle(.borderedProminent)
        } else {
            button.buttonStyle(.bordered)
        }
    }

    private func rate(_ verdict: RunVerdict, thanks: String) async throws {
        try await app.api.rateRun(runId: run.id, verdict)
        app.show(thanks)
        await onRated()
    }
}

// MARK: - Working: tell the team something

/// While a run works: a message for the team (when it lands: now, after this step, or as an interruption). For a
/// loop it steers the Master.
struct RunReplyBar: View {
    @Environment(AppModel.self) private var app
    let runId: String
    let isLoop: Bool
    @State private var text = ""
    @State private var mode: RunReplyMode = .steer

    private var placeholder: String { isLoop ? "Steer the loop…" : "Tell the team something…" }

    var body: some View {
        VStack(spacing: 8) {
            if !isLoop {
                Picker("When", selection: $mode) {
                    ForEach(RunReplyMode.allCases) { m in
                        Text(m.label).tag(m)
                    }
                }
                .pickerStyle(.segmented)
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField(placeholder, text: $text, axis: .vertical)
                    .lineLimit(2...6)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 8)
                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                ActButton("Send") { try await send() }
                    .buttonStyle(.borderedProminent)
                    .disabled(text.trimmed.isEmpty)
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 10)
        .background(.bar)
    }

    private func send() async throws {
        try await app.api.replyToRun(runId: runId, text: text.trimmed, mode: mode)
        text = ""
        app.show("Sent")
    }
}
