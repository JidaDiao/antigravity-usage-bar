import AppKit
import QuartzCore
import SwiftUI

/// Owns the menu bar item and the floating usage panel.
/// `MenuBarExtra` can neither animate its label nor follow the system appearance reliably,
/// so the item and panel are driven from AppKit directly.
@MainActor
final class StatusItemController: NSObject {
    private static let cardWidth: CGFloat = 380
    private static let sideMargin: CGFloat = 28
    private static let topInset: CGFloat = 6
    private static let bottomMargin: CGFloat = 44
    private static let maxCardHeight: CGFloat = 720

    private let store: UsageStore
    private let updater: AppUpdater
    private let remoteSync: RemoteSyncManager
    private let state: PanelState
    private let statusItem: NSStatusItem
    private let panel: UsagePanelWindow
    private var eventMonitors: [Any] = []
    private var observers: [NSObjectProtocol] = []
    private var needleTimer: Timer?
    private var hideTask: Task<Void, Never>?
    private var wakeCheckTask: Task<Void, Never>?
    private var updateBadgeDot: StatusBarBadgeDotView?
    private var lastHiddenAt = Date.distantPast
    private var seenIncreaseTick = 0

    init(store: UsageStore, updater: AppUpdater, remoteSync: RemoteSyncManager) {
        self.store = store
        self.updater = updater
        self.remoteSync = remoteSync
        let state = PanelState(preferCycle: remoteSync.shouldPreferCycle)
        self.state = state
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)

        let hosting = NSHostingView(rootView: PanelRoot(
            store: store,
            updater: updater,
            remoteSync: remoteSync,
            state: state,
            cardWidth: Self.cardWidth,
            sideMargin: Self.sideMargin,
            topInset: Self.topInset
        ))
        hosting.sizingOptions = []
        panel = UsagePanelWindow(contentView: hosting)
        super.init()

        configureButton()
        updater.onStateChange = { [weak self] in self?.updateMenuBarBadge() }
        updateMenuBarBadge()
        store.onSnapshotChange = { [weak self] in self?.handleSnapshotChange() }
        #if DEBUG
        // Local preview hooks:
        //   --show-panel            open the panel right after launch
        //   --snapshot <directory>  also write light/dark PNGs of the open panel, then quit
        let arguments = CommandLine.arguments
        if arguments.contains("--show-panel") || arguments.contains("--snapshot") {
            Task { [weak self] in
                try? await Task.sleep(for: .milliseconds(600))
                self?.showPanel()
                if let index = arguments.firstIndex(of: "--snapshot"), arguments.indices.contains(index + 1) {
                    await self?.writeSnapshots(to: URL(fileURLWithPath: arguments[index + 1]))
                }
            }
        }
        #endif
        observers.append(NotificationCenter.default.addObserver(
            forName: UserDefaults.didChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.updateTitle() }
        })
        let workspace = NSWorkspace.shared.notificationCenter
        observers.append(workspace.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification,
            object: nil,
            queue: .main
        ) { [weak self] notification in
            let activated = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            guard activated != NSRunningApplication.current else { return }
            MainActor.assumeIsolated { self?.hidePanel() }
        })
        observers.append(workspace.addObserver(
            forName: NSWorkspace.activeSpaceDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.hidePanel() }
        })
        observers.append(workspace.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.scheduleWakeUpdateCheck() }
        })
        observers.append(NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self, self.state.isPresented else { return }
                self.positionPanel()
            }
        })
    }

    // MARK: Menu bar item

    private func configureButton() {
        guard let button = statusItem.button else { return }
        button.image = GaugeIcon.image(needleAngle: 0)
        button.imagePosition = .imageLeading
        button.target = self
        button.action = #selector(togglePanel(_:))
        button.sendAction(on: [.leftMouseDown, .rightMouseDown])
        button.toolTip = "Antigravity 用量"
        button.setAccessibilityLabel("Antigravity Usage Bar")

        let dot = StatusBarBadgeDotView()
        dot.translatesAutoresizingMaskIntoConstraints = false
        dot.isHidden = true
        button.addSubview(dot)
        NSLayoutConstraint.activate([
            dot.widthAnchor.constraint(equalToConstant: 6),
            dot.heightAnchor.constraint(equalToConstant: 6),
            dot.leadingAnchor.constraint(equalTo: button.leadingAnchor, constant: 18),
            dot.topAnchor.constraint(equalTo: button.topAnchor, constant: 3),
        ])
        updateBadgeDot = dot

        updateTitle()
    }

    private func updateMenuBarBadge() {
        guard let button = statusItem.button else { return }
        if let release = updater.availableRelease {
            updateBadgeDot?.isHidden = false
            button.toolTip = "Antigravity 用量 · 有新版本 \(release.version.displayString)"
            button.setAccessibilityLabel("Antigravity Usage Bar，有新版本 \(release.version.displayString)")
        } else {
            updateBadgeDot?.isHidden = true
            button.toolTip = "Antigravity 用量"
            button.setAccessibilityLabel("Antigravity Usage Bar")
        }
    }

    private func scheduleWakeUpdateCheck() {
        wakeCheckTask?.cancel()
        wakeCheckTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(5))
            guard !Task.isCancelled else { return }
            self?.updater.checkIfNeededOnPanelOpen()
        }
    }

    private func updateTitle() {
        guard let button = statusItem.button else { return }
        let show = UserDefaults.standard.object(forKey: PanelDefaults.showTodayInMenuBar) as? Bool ?? true
        guard show, let total = store.snapshot?.reports[.today]?.overall.tokens.total else {
            if !button.title.isEmpty { button.title = "" }
            return
        }
        let title = " " + TokenFormatter.compact(total)
        guard button.attributedTitle.string != title else { return }
        button.attributedTitle = NSAttributedString(string: title, attributes: [
            .font: NSFont.monospacedDigitSystemFont(ofSize: 12.5, weight: .medium),
        ])
    }

    private func handleSnapshotChange() {
        updateTitle()
        if store.usageIncreaseTick != seenIncreaseTick {
            seenIncreaseTick = store.usageIncreaseTick
            sweepNeedle()
        }
    }

    /// Needle swings back, overshoots and settles: a quiet "usage just moved" signal in the menu bar.
    private func sweepNeedle() {
        guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
        needleTimer?.invalidate()
        let start = CACurrentMediaTime()
        needleTimer = Timer.scheduledTimer(withTimeInterval: 1.0 / 60, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.advanceNeedle(start: start) }
        }
    }

    private func advanceNeedle(start: CFTimeInterval) {
        let progress = (CACurrentMediaTime() - start) / GaugeIcon.sweepDuration
        if progress >= 1 {
            needleTimer?.invalidate()
            needleTimer = nil
            statusItem.button?.image = GaugeIcon.image(needleAngle: 0)
        } else {
            statusItem.button?.image = GaugeIcon.image(needleAngle: GaugeIcon.sweepAngle(at: progress))
        }
    }

    // MARK: Panel

    @objc private func togglePanel(_ sender: Any?) {
        if state.isPresented {
            hidePanel()
        } else if Date().timeIntervalSince(lastHiddenAt) > 0.25 {
            // A click on the icon can also reach the outside-click monitor first; without this guard
            // that click would close the panel and the button action would immediately reopen it.
            showPanel()
        }
    }

    private var buttonScreenRect: NSRect? {
        guard let button = statusItem.button, let window = button.window else { return nil }
        return window.convertToScreen(button.convert(button.bounds, to: nil))
    }

    private func showPanel() {
        hideTask?.cancel()
        positionPanel()
        panel.orderFrontRegardless()
        panel.makeKey()
        statusItem.button?.highlight(true)
        store.setPanelVisible(true)
        remoteSync.setPanelVisible(true)
        remoteSync.reloadGuardStatus()
        updater.checkIfNeededOnPanelOpen()

        state.openedAt = Date()
        state.openCount += 1
        state.isPresented = true
        // Let the first frame render in its hidden state so the open choreography has a start point.
        Task { [state] in
            try? await Task.sleep(for: .milliseconds(16))
            if state.isPresented { state.appeared = true }
        }
        installMonitors()
    }

    func openRemoteSyncSettings() {
        NSApplication.shared.activate(ignoringOtherApps: true)
        if !state.isPresented {
            showPanel()
        } else {
            panel.orderFrontRegardless()
            panel.makeKey()
        }
        state.setSettings(true)
        state.remoteSyncFocusTick += 1
    }

    private func hidePanel() {
        guard state.isPresented else { return }
        state.isPresented = false
        lastHiddenAt = Date()
        statusItem.button?.highlight(false)
        store.setPanelVisible(false)
        remoteSync.setPanelVisible(false)
        removeMonitors()
        hideTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(240))
            guard let self, !Task.isCancelled, !self.state.isPresented else { return }
            self.panel.orderOut(nil)
            self.state.resetAfterClose()
        }
    }

    private func positionPanel() {
        guard let button = statusItem.button,
              let buttonWindow = button.window,
              let screen = buttonWindow.screen ?? NSScreen.main else { return }
        let buttonRect = buttonWindow.convertToScreen(button.convert(button.bounds, to: nil))
        let visible = screen.visibleFrame
        let top = min(buttonRect.minY, visible.maxY)
        let cardHeight = min(Self.maxCardHeight, top - visible.minY - Self.topInset - 16)
        state.maxCardHeight = cardHeight

        let width = Self.cardWidth + Self.sideMargin * 2
        let height = Self.topInset + cardHeight + Self.bottomMargin
        let cardX = min(max(buttonRect.minX - 4, visible.minX + 8), visible.maxX - 8 - Self.cardWidth)
        panel.setFrame(
            NSRect(x: cardX - Self.sideMargin, y: top - height, width: width, height: height),
            display: false
        )
    }

    private func refresh() {
        state.refreshSpin += 1
        remoteSync.refreshCycleSummary(force: true)
        Task { await store.refresh(forceAccount: true) }
    }

    #if DEBUG
    private func writeSnapshots(to directory: URL) async {
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let shots: [(String, NSAppearance.Name, UsageRange, Bool)] = [
            ("dark-today", .darkAqua, .today, false),
            ("dark-week", .darkAqua, .week, false),
            ("light-week", .aqua, .week, false),
            ("dark-settings", .darkAqua, .week, true),
        ]
        for (name, appearance, range, settings) in shots {
            panel.appearance = NSAppearance(named: appearance)
            state.range = range
            state.showSettings = settings
            try? await Task.sleep(for: .seconds(2.5))
            guard let view = panel.contentView,
                  let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { continue }
            view.cacheDisplay(in: view.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: directory.appending(path: "\(name).png"))
        }
        NSApplication.shared.terminate(nil)
    }
    #endif

    // MARK: Events

    private func installMonitors() {
        removeMonitors()
        if let global = NSEvent.addGlobalMonitorForEvents(
            matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown],
            handler: { [weak self] _ in
                MainActor.assumeIsolated {
                    guard let self else { return }
                    // Clicks on our own menu bar icon are handled by the toggle action.
                    if let rect = self.buttonScreenRect, rect.contains(NSEvent.mouseLocation) { return }
                    self.hidePanel()
                }
            }
        ) {
            eventMonitors.append(global)
        }
        if let local = NSEvent.addLocalMonitorForEvents(
            matching: [.keyDown, .leftMouseDown, .rightMouseDown],
            handler: { [weak self] event in
                let consumed = MainActor.assumeIsolated { self?.handleLocal(event) ?? false }
                return consumed ? nil : event
            }
        ) {
            eventMonitors.append(local)
        }
    }

    private func removeMonitors() {
        eventMonitors.forEach(NSEvent.removeMonitor)
        eventMonitors.removeAll()
    }

    /// Returns true when the event was handled and should not continue down the responder chain.
    private func handleLocal(_ event: NSEvent) -> Bool {
        switch event.type {
        case .leftMouseDown, .rightMouseDown:
            // The window is larger than the card (room for the shadow); clicks beside the card dismiss.
            guard event.window === panel else { return false }
            let location = event.locationInWindow
            let flipped = CGPoint(x: location.x, y: panel.frame.height - location.y)
            if !state.cardFrame.contains(flipped) {
                hidePanel()
                return true
            }
            return false
        case .keyDown:
            return handleKey(event)
        default:
            return false
        }
    }

    private func handleKey(_ event: NSEvent) -> Bool {
        guard panel.isKeyWindow else { return false }
        let modifiers = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let editingText = panel.firstResponder is NSText
        let hasMarkedText = (panel.firstResponder as? NSTextInputClient)?.hasMarkedText() == true

        if event.keyCode == 53 {
            if hasMarkedText { return false }
            if !state.handleEscape() { hidePanel() }
            return true
        }
        let key = event.charactersIgnoringModifiers?.lowercased() ?? ""
        if editingText {
            if modifiers == .command {
                switch key {
                case "c": return NSApp.sendAction(#selector(NSText.copy(_:)), to: nil, from: nil)
                case "v": return NSApp.sendAction(#selector(NSText.paste(_:)), to: nil, from: nil)
                case "x": return NSApp.sendAction(#selector(NSText.cut(_:)), to: nil, from: nil)
                case "a": return NSApp.sendAction(#selector(NSText.selectAll(_:)), to: nil, from: nil)
                case "z": return NSApp.sendAction(Selector(("undo:")), to: nil, from: nil)
                default: break
                }
            } else if modifiers == [.command, .shift], key == "z" {
                return NSApp.sendAction(Selector(("redo:")), to: nil, from: nil)
            }
        }
        if modifiers == .command {
            switch key {
            case "r": refresh()
            case "u":
                guard updater.hasPendingUpdate, !updater.isBusy else { return false }
                updater.triggerPrimaryUpdateAction()
            case ",": state.setSettings(true)
            case "w": hidePanel()
            case "q": NSApplication.shared.terminate(nil)
            default: return false
            }
            return true
        }
        if modifiers.isEmpty, !state.showSettings, let digit = Int(key), (1...UsageRange.allCases.count).contains(digit) {
            state.selectRange(UsageRange.allCases[digit - 1])
            return true
        }
        return false
    }
}

// MARK: - Window

final class UsagePanelWindow: NSPanel {
    convenience init(contentView view: NSView) {
        self.init(
            contentRect: NSRect(x: 0, y: 0, width: 436, height: 640),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: true
        )
        isFloatingPanel = true
        level = .statusBar
        hidesOnDeactivate = false
        isOpaque = false
        backgroundColor = .clear
        // The SwiftUI card draws its own shadow so it can follow the animated height.
        hasShadow = false
        isMovable = false
        animationBehavior = .none
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient, .ignoresCycle]
        view.autoresizingMask = [.width, .height]
        contentView = view
    }

    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

// MARK: - Menu bar icon

enum GaugeIcon {
    static let sweepDuration: Double = 0.95

    /// `needleAngle` is in degrees, positive = clockwise (matches the CSS draft).
    static func image(needleAngle: CGFloat) -> NSImage {
        let image = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { _ in
            let center = NSPoint(x: 9, y: 7.4)
            NSColor.black.set()

            let arc = NSBezierPath()
            arc.appendArc(withCenter: center, radius: 6.8, startAngle: -35, endAngle: 215, clockwise: false)
            arc.lineWidth = 1.6
            arc.lineCapStyle = .round
            arc.stroke()

            let radians = (50 - needleAngle) * .pi / 180
            let needle = NSBezierPath()
            needle.move(to: center)
            needle.line(to: NSPoint(x: center.x + 4.8 * cos(radians), y: center.y + 4.8 * sin(radians)))
            needle.lineWidth = 1.6
            needle.lineCapStyle = .round
            needle.stroke()

            NSBezierPath(ovalIn: NSRect(x: center.x - 1.4, y: center.y - 1.4, width: 2.8, height: 2.8)).fill()
            return true
        }
        image.isTemplate = true
        image.accessibilityDescription = "Antigravity Usage Bar"
        return image
    }

    static func sweepAngle(at progress: Double) -> CGFloat {
        func easeOut(_ x: Double) -> Double { 1 - pow(1 - x, 3) }
        func easeInOut(_ x: Double) -> Double { x < 0.5 ? 4 * x * x * x : 1 - pow(-2 * x + 2, 3) / 2 }
        switch progress {
        case ..<0.22: return CGFloat(-78 * easeOut(progress / 0.22))
        case ..<0.62: return CGFloat(-78 + 92 * easeInOut((progress - 0.22) / 0.4))
        default: return CGFloat(14 * (1 - easeOut((progress - 0.62) / 0.38)))
        }
    }
}

private final class StatusBarBadgeDotView: NSView {
    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override var wantsUpdateLayer: Bool { true }

    override func updateLayer() {
        guard let layer else { return }
        layer.cornerRadius = 3
        layer.backgroundColor = NSColor.controlAccentColor.cgColor
        layer.borderWidth = 1
        layer.borderColor = NSColor.windowBackgroundColor.withAlphaComponent(0.75).cgColor
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        needsDisplay = true
    }
}
