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

    // Staying pinned to the newest item (the chat thread's rules): follow new items only while you're at the bottom
    // and not touching the list; otherwise count them on the jump button.
    @State private var position = ScrollPosition(edge: .bottom)
    @State private var stick = true
    @State private var phase: ScrollPhase = .idle
    @State private var unseen = 0
    /// Stops from here (the heavy haptic) and runs that finished while open (success).
    @State private var stopped = 0
    @State private var finished = 0
    @Environment(\.accessibilityReduceMotion) private var reduce

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                header
                items
                if let run, !run.isActive {
                    RunOutcomeCard(run: run) { await refresh() }
                        .transition(.arrive(reduce: reduce))
                }
            }
            .padding()
            .scrollTargetLayout()
            .motion(Motion.smooth, value: active)
        }
        .scrollPosition($position)
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        .defaultScrollAnchor(.top, for: .sizeChanges)
        .scrollDismissesKeyboard(.interactively)
        .onScrollPhaseChange { _, new in phase = new }
        .onScrollGeometryChange(for: Bool.self) { g in
            g.distanceFromBottom < 60
        } action: { _, near in
            stick = near
            if near { unseen = 0 }
        }
        .onChange(of: timeline.count) { old, new in
            guard stick, phase == .idle else {
                if !stick { unseen += max(0, new - old) }
                return
            }
            var t = Transaction()
            t.disablesAnimations = true
            withTransaction(t) { position.scrollTo(edge: .bottom) }
        }
        .overlay(alignment: .bottomTrailing) { jumpButton }
        .motion(Motion.lively, value: stick)
        .forgeBar(.bottom) {
            if active {
                RunReplyBar(runId: runId, isLoop: isLoop)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { toolbarContent }
        .refreshable { await refresh() }
        .task(id: app.stamp(.runs)) { await poll() }
        .task { await follow() }
        .onChange(of: active) { was, now in
            if was && !now && Tone(status: run?.status ?? "") == .ok { finished += 1 }
        }
        .sensoryFeedback(.success, trigger: finished)
        .sensoryFeedback(.destructive, trigger: stopped)
    }

    // MARK: parts

    @ViewBuilder private var jumpButton: some View {
        if !stick {
            Button {
                withMotion(Motion.smooth) { position.scrollTo(edge: .bottom) }
            } label: {
                Image(systemName: "arrow.down")
                    .font(.body.weight(.semibold))
                    .frame(width: 44, height: 44)
                    .overlay(alignment: .topTrailing) {
                        if unseen > 0 {
                            Text("\(unseen)")
                                .font(.caption2.bold())
                                .monospacedDigit()
                                .contentTransition(.numericText(value: Double(unseen)))
                                .padding(.horizontal, 5)
                                .frame(minWidth: 18, minHeight: 18)
                                .background(Color.emberFill, in: Capsule())
                                .foregroundStyle(Color.onEmber)
                                .offset(x: 4, y: -4)
                                .transition(.pop(reduce: reduce))
                        }
                    }
                    .contentShape(Circle())
            }
            .buttonStyle(.plain)
            .floatingGlass(in: Circle(), interactive: true)
            .padding(.trailing, Space.l)
            .padding(.bottom, Space.s)
            .transition(.pop(reduce: reduce))
            .motion(Motion.snappy, value: unseen)
            .accessibilityLabel(unseen > 0 ? "\(unseen) new, scroll to the end" : "Scroll to the end")
        }
    }

    @ToolbarContentBuilder
    private var toolbarContent: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            if active {
                ActButton(role: .destructive, confirm: "Stop this run?\n\nThe team stops where it is. What it did so far stays.",
                          confirmLabel: "Stop") {
                    try await app.api.stop(runId: runId)
                    stopped += 1
                    await refresh()
                } label: {
                    Label("Stop", systemImage: "stop.circle").labelStyle(.titleAndIcon)
                }
                .tint(Color.bad)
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
                    .monospacedDigit()
                    .foregroundStyle(.secondary)
                    .contentTransition(.opacity)
            }
            .motion(Motion.snappy, value: run.status)
        }
        if let loopState {
            RunLoopCard(runId: runId, state: loopState, runStatus: run?.status) { await refresh() }
        }
    }

    @ViewBuilder
    private var items: some View {
        if timeline.isEmpty {
            if !streamDone {
                RunStarting()
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 24)
                    .transition(.opacity)
            }
        } else {
            let lastId = timeline.events.last?.id
            ForEach(timeline.events) { event in
                RunItemView(item: event.item, runId: runId)
                    // only the newest step of a live run fades in; see `Arrival`
                    .arrival(fresh: active && event.id == lastId, reduce: reduce)
            }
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

// MARK: - Starting

/// Before the first item: three dots breathing in turn (still under Reduce Motion) and "Starting…".
private struct RunStarting: View {
    @Environment(\.accessibilityReduceMotion) private var reduce

    var body: some View {
        HStack(spacing: Space.s) {
            Image(systemName: "ellipsis")
                .font(.title3.weight(.bold))
                .foregroundStyle(.secondary)
                .symbolEffect(.variableColor.iterative.dimInactiveLayers.nonReversing, options: .repeating, isActive: !reduce)
            Text("Starting…")
                .foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Starting")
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
            Label {
                Text(state.goal).font(.headline).fixedSize(horizontal: false, vertical: true)
            } icon: {
                Image(systemName: "target").foregroundStyle(Color.ember)
            }
            .accessibilityAddTraits(.isHeader)
            Text(state.progressLine)
                .font(.footnote)
                .monospacedDigit()
                .foregroundStyle(.secondary)
                .contentTransition(.numericText())
            if !state.checklist.isEmpty {
                checklist
            }
            buttons
        }
        .card()
        .motion(Motion.snappy, value: state.progressLine)
        .motion(Motion.snappy, value: state.checklist.map(\.done))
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
                    ActButton {
                        try await app.api.pauseLoop(runId: runId)
                        await onChange()
                    } label: {
                        Label("Pause", systemImage: "pause.fill")
                    }
                    .buttonStyle(.bordered)
                }
                if resume {
                    ActButton {
                        try await app.api.resumeLoop(runId: runId, extraLoops: 3)
                        await onChange()
                    } label: {
                        Label("Resume (+3 loops)", systemImage: "play.fill")
                    }
                    .buttonStyle(.bordered)
                }
            }
            .controlSize(.regular)
            .tint(Color.emberText)
            .transition(.opacity)
        }
    }
}

/// A checklist item: done or not, and the Master's evidence (a tooltip on the web). Ticking it off morphs the
/// circle into a check.
struct RunLoopCheckRow: View {
    let check: LoopCheck

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: check.done ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(check.done ? Color.ok : Color.secondary)
                .contentTransition(.symbolEffect(.replace))
            VStack(alignment: .leading, spacing: 2) {
                Text(check.item)
                    .font(.subheadline)
                if !check.evidence.isEmpty {
                    Text(check.evidence)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityValue(check.done ? "Done" : "Not done")
    }
}

// MARK: - Finished: how did it go?

/// The user's verdict on a finished run, for the Coach. The picked verdict fills in its colour and bounces.
struct RunOutcomeCard: View {
    @Environment(AppModel.self) private var app
    let run: RunDetail
    let onRated: () async -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("How did it go?")
                .font(.headline)
                .accessibilityAddTraits(.isHeader)
            HStack(spacing: 10) {
                verdictButton(.good, title: "Good result", icon: "hand.thumbsup", thanks: "Thanks")
                verdictButton(.bad, title: "Bad result", icon: "hand.thumbsdown", thanks: "Thanks. The Coach will look at what went wrong.")
            }
            .controlSize(.regular)
        }
        .card()
    }

    @ViewBuilder
    private func verdictButton(_ verdict: RunVerdict, title: String, icon: String, thanks: String) -> some View {
        let picked = run.hasOutcome(verdict)
        let button = ActButton(action: { try await rate(verdict, thanks: thanks) }) {
            Label(title, systemImage: picked ? icon + ".fill" : icon)
                .symbolEffect(.bounce, value: picked)
                .frame(maxWidth: .infinity)
        }
        .accessibilityAddTraits(picked ? .isSelected : [])
        if picked {
            // white on the light tones, ink on the dark ones: both pass contrast
            button.buttonStyle(.borderedProminent)
                .tint(verdict == .good ? Color.ok : Color.bad)
                .foregroundStyle(Color(.systemBackground))
        } else {
            button.buttonStyle(.bordered)
        }
    }

    private func rate(_ verdict: RunVerdict, thanks: String) async throws {
        try await app.api.rateRun(runId: run.id, verdict)
        app.show(thanks, kind: .success)
        await onRated()
    }
}

// MARK: - Working: tell the team something

/// While a run works: a message for the team, in the composer's shape (a rounded field with the send arrow). When
/// it lands (now, after this step, or as an interruption) is a chip at the field's leading edge. For a loop it
/// steers the Master.
struct RunReplyBar: View {
    @Environment(AppModel.self) private var app
    let runId: String
    let isLoop: Bool
    @State private var text = ""
    @State private var mode: RunReplyMode = .steer
    @State private var sent = 0
    @FocusState private var focused: Bool

    private var placeholder: String { isLoop ? "Steer the loop…" : "Tell the team something…" }
    private var empty: Bool { text.trimmed.isEmpty }

    var body: some View {
        HStack(alignment: .bottom, spacing: Space.s) {
            HStack(alignment: .bottom, spacing: Space.s) {
                if !isLoop { whenChip }
                TextField(placeholder, text: $text, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($focused)
                    .padding(.vertical, 11)
            }
            .padding(.leading, isLoop ? 14 : 6)
            .padding(.trailing, 14)
            .modifier(ReplyFieldSurface())
            ActButton(action: { try await send() }) {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.title)
                    .symbolRenderingMode(.palette)
                    .foregroundStyle(Color.onEmber, empty ? Color(.systemGray3) : Color.emberFill)
                    .symbolEffect(.bounce.up, value: sent)
                    .frame(width: 44, height: 44)
                    .contentShape(Circle())
            }
            .buttonStyle(.plain)
            .disabled(empty)
            .accessibilityLabel("Send")
        }
        .motion(Motion.snappy, value: empty)
        .sensoryFeedback(.send, trigger: sent)
        .barPadding()
    }

    /// "Now ▾": when the message lands.
    private var whenChip: some View {
        Menu {
            Picker("When it lands", selection: $mode) {
                ForEach(RunReplyMode.allCases) { m in
                    Text(m.label).tag(m)
                }
            }
        } label: {
            HStack(spacing: 3) {
                Text(chipLabel)
                Image(systemName: "chevron.down").imageScale(.small)
            }
            .font(.footnote.weight(.semibold))
            .foregroundStyle(Color.emberText)
            .padding(.horizontal, 10)
            .frame(minHeight: 30)
            .background(Color.emberSoft, in: Capsule())
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .accessibilityLabel("When it lands: \(mode.label)")
    }

    private var chipLabel: String {
        switch mode {
        case .steer: "Now"
        case .queue: "After step"
        case .interrupt: "Interrupt"
        }
    }

    private func send() async throws {
        try await app.api.replyToRun(runId: runId, text: text.trimmed, mode: mode)
        text = ""
        sent += 1
        app.show("Sent", kind: .success)
    }
}

/// The reply field's surface: glass on iOS 26, the secondary background on iOS 18.
private struct ReplyFieldSurface: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 26, *) {
            content.glassEffect(.regular.interactive(), in: .rect(cornerRadius: 22))
        } else {
            content.background(Color(.secondarySystemBackground), in: .forge(22))
        }
    }
}
