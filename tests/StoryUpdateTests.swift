import Foundation

extension RepositorySyncTests {
  static func checkStoryUpdates(_ root: URL) async throws {
    let address = "git@github.com:Example/Separate.git", pass = UUID().uuidString
    let remote = root.appendingPathComponent("stories.git")
    let keys = RepositoryKeys()
    func client(_ name: String, delay: Duration? = nil) -> Store {
      let service = SyncService(secrets: keys) { dir, input in
        precondition(input == address)
        return try GitStore(folder: dir.appendingPathComponent("objects.git"), remote: remote.path)
      }
      // A slow manual scenario must not turn pending edits into competing uploads.
      let folder = root.appendingPathComponent("separate-" + name)
      if let delay { return Store(root: folder, syncService: service, syncDelay: delay) }
      let store = Store(root: folder, syncService: service)
      store.manualStorySync = true
      return store
    }
    func add(_ store: Store, _ name: String) -> String {
      precondition(store.change("project", ["name": name]))
      return store.workspace!.space.storyID
    }
    func task(_ store: Store, _ title: String) {
      precondition(store.change("new", ["name": title, "day": "2026-12-20", "due": 900]))
    }
    func catalog(_ store: Store) throws -> RepositoryCatalog {
      try store.syncService.catalog(root: store.root, address: address, password: pass)
    }
    func picker(_ store: Store) async throws -> RepositoryCatalog {
      try await store.storyCatalog(for: store.sync, password: pass, restore: true)
    }
    // Check the actual Git object cache. Merely hiding the story from the UI is insufficient.
    func has(_ store: Store, _ revision: String) throws -> Bool {
      let git = try store.syncService.open(store.root, address)
      let process = Process()
      process.executableURL = URL(fileURLWithPath: "/usr/bin/git")
      process.arguments = ["--git-dir=" + git.folder.path, "cat-file", "-e", revision + "^{commit}"]
      process.standardError = FileHandle.nullDevice
      try process.run()
      process.waitUntilExit()
      return process.terminationStatus == 0
    }
    let host = client("host")
    let c = add(host, "Story-C")
    task(host, "C must stay remote")
    try await host.updateStories(SyncInfo(address: address), adding: [c], password: pass, expected: "")
    let first = try catalog(host)
    let c1 = first.directory.stories.first!.revision
    let user = client("user")
    let a = add(user, "Story-A"), b = add(user, "Story-B")
    let personal = add(user, "never linked")
    let view = try catalog(user)
    precondition(view.directory.stories.map(\.id) == [c])
    try await user.updateStories(SyncInfo(address: address), adding: [a, b], password: pass, expected: view.head)
    let after = try catalog(user)
    let fetchedC = try has(user, c1)
    precondition(!fetchedC && Set(user.sync.storyIDs!) == [a,b] && !user.hasLocalChanges)
    precondition(user.workspace!.space.storyID == personal && !user.workspace!.sharingCurrentStory)
    precondition(!user.workspace!.stories.contains { $0.id == c })
    precondition(after.directory.stories.first(where: { $0.id == c })?.revision == c1)
    precondition(Set(after.directory.stories.map(\.id)) == [a,b,c])
    let b1 = after.directory.stories.first { $0.id == b }!.revision

    // Available but unchecked stories do not constitute pending work.
    let clean = try await picker(user)
    precondition(clean.joinableStories(for: user.sync).map(\.id) == [c])
    precondition(!clean.canJoin([], in: user.sync) && clean.canJoin([c], in: user.sync))
    precondition(!clean.canJoin([personal], in: user.sync) && !clean.canJoin([a, c], in: user.sync))
    let cleared = try await picker(user)
    precondition(!cleared.canJoin([], in: user.sync))

    let chooser = client("chooser")
    try await chooser.updateStories(SyncInfo(address: address), joining: [b], password: pass)
    task(chooser, "pending local B")
    let originalB = try chooser.query("shared")
    let guest = client("guest")
    try await guest.updateStories(SyncInfo(address: address), joining: [a], password: pass, expected: after.head)
    let onlyB = client("only-b")
    try await onlyB.updateStories(SyncInfo(address: address), joining: [b], password: pass)
    task(onlyB, "unrelated B")
    try await onlyB.updateStories(onlyB.sync)
    let interim = try catalog(onlyB)
    let unrelatedB = interim.directory.stories.first { $0.id == b }!.revision
    // Joining A and C must neither upload local B nor pull its remote edit.
    await chooser.checkForUpdates()
    precondition(chooser.hasLocalChanges && chooser.sync.incomingStoryIDs == [b])
    let choices = try await picker(chooser)
    precondition(choices.canJoin([a, c], in: chooser.sync) && !choices.canJoin([], in: chooser.sync))
    try await chooser.updateStories(chooser.sync, joining: [a, c], expected: choices.head)
    let joined = client("chooser")
    let joinedData = try OrderedJSON(joined.query("shared")).rows
    let joinedCatalog = try await picker(joined)
    let loadedUnselected = try has(joined, unrelatedB)
    precondition(joinedCatalog.head == interim.head && !loadedUnselected)
    precondition(OrderedJSON.array(joinedData.filter { $0.storyID == b }).json == originalB)
    precondition(joined.hasLocalChanges && joined.hasSyncUpdate && joined.sync.incomingStoryIDs == [b])
    precondition(joined.sync.remoteStoryIDs == [a, b, c] && joinedCatalog.joinableStories(for: joined.sync).isEmpty)
    precondition(!joinedCatalog.canJoin([], in: joined.sync) && !joinedCatalog.canJoin([b], in: joined.sync))
    await guest.checkForUpdates()
    let unrelated = try await picker(guest)
    precondition(!unrelated.canJoin([], in: guest.sync))
    let downloadedB = try has(guest, unrelatedB)
    precondition(!downloadedB && guest.checkError == nil && !guest.hasAvatarNotification && !guest.currentStoryHasUpdate)
    precondition(guest.sync.head == after.head && guest.sync.incomingHead == nil)
    let recheck = client("guest")
    await recheck.checkForUpdates()
    precondition(!recheck.hasSyncUpdate && recheck.sync.head == after.head)
    let loadedB = try has(guest, b1), loadedC = try has(guest, c1)
    precondition(!loadedB && !loadedC && guest.workspace!.stories.map(\.id) == [a])
    let pendingB = try await picker(user)
    let changedIDs = try user.syncService.changedStories(git: user.syncService.open(user.root, address),
      info: user.sync, head: pendingB.head)
    precondition(!user.hasSyncUpdate && changedIDs == [b])
    precondition(!pendingB.canJoin([], in: user.sync) && pendingB.canJoin([c], in: user.sync))
    task(guest, "concurrent guest A")
    let pendingA = try await picker(guest)
    precondition(guest.hasChanges(in: guest.sync) && !pendingA.canJoin([], in: guest.sync))
    precondition(pendingA.canJoin([b, c], in: guest.sync))
    user.select(a)
    task(user, "concurrent user A")
    user.select(b)
    task(user, "B revision two")
    let updated = await user.synchronizeAll(.update)
    precondition(updated.count == 1 && !updated[0].failed && !user.hasLocalChanges)
    await guest.checkForUpdates()
    precondition(!guest.hasAvatarNotification && guest.currentStoryHasUpdate && guest.sync.incomingStoryIDs == [a])
    let unread = client("guest")
    precondition(unread.hasSyncUpdate && unread.hasLocalChanges)
    let cachedA = try has(guest, catalog(user).directory.stories.first { $0.id == a }!.revision)
    precondition(!cachedA)
    let hostUpdate = await host.synchronizeAll(.update)
    precondition(!hostUpdate[0].failed && host.sync.storyIDs == [c])
    task(host, "C revision two")
    try await host.updateStories(host.sync)
    let changed = try catalog(host)
    let b2 = changed.directory.stories.first { $0.id == b }!.revision
    let c2 = changed.directory.stories.first { $0.id == c }!.revision
    precondition(b2 != b1 && c2 != c1)
    await guest.checkForUpdates()
    precondition(guest.hasSyncUpdate && guest.sync.incomingStoryIDs == [a])
    let merged = await guest.synchronizeAll(.update)
    precondition(merged.count == 1 && !merged[0].failed && !guest.hasLocalChanges && !guest.hasSyncUpdate)
    let synced = try await picker(guest)
    precondition(!synced.canJoin([], in: guest.sync))
    let guestData = try guest.query("repos")
    precondition(guestData.contains("concurrent user A") && guestData.contains("concurrent guest A"))
    let seenB = try has(guest, b2), seenC = try has(guest, c2)
    precondition(!seenB && !seenC && !guestData.contains("revision two"))
    let result = try catalog(guest)
    precondition(result.directory.stories.first { $0.id == b }?.revision == b2)
    precondition(result.directory.stories.first { $0.id == c }?.revision == c2)
    let full = try host.syncService.load(root: host.root, address: address, password: pass)
    precondition(full.content.contains("concurrent guest A") && full.content.contains("concurrent user A"))
    precondition(full.content.contains("B revision two") && full.content.contains("C revision two"))
    precondition(!full.content.contains("never linked"))
    precondition(chooser.hasLocalChanges && !full.content.contains("pending local B"))
    let noChange = try await guest.updateStories(guest.sync)
    let same = try catalog(guest)
    precondition(!noChange && result.head == same.head)

    let all = client("all")
    try await all.updateStories(SyncInfo(address: address), joining: [a,b,c], password: pass)
    task(host, "unread C")
    try await host.updateStories(host.sync)
    await all.checkForUpdates()
    precondition(all.hasSyncUpdate && all.sync.incomingStoryIDs == [c])
    all.select(c)
    precondition(all.currentStoryHasUpdate && !all.hasAvatarNotification)
    try await all.leaveStory(b)
    precondition(all.hasSyncUpdate && all.currentStoryHasUpdate)
    try await all.leaveStory(c)
    precondition(!all.hasSyncUpdate && !all.currentStoryHasUpdate && !all.hasAvatarNotification)
    let back = client("all")
    precondition(back.sync.storyIDs == [a] && !back.hasLocalChanges)
    task(back, "only A remains")
    task(host, "C revision three")
    try await host.updateStories(host.sync)
    let changedC = try catalog(host).directory.stories.first { $0.id == c }!.revision
    await back.checkForUpdates()
    precondition(!back.hasAvatarNotification && !back.currentStoryHasUpdate && back.checkError == nil && back.hasLocalChanges)
    try await back.updateStories(back.sync)
    let hidden = try has(back, changedC)
    precondition(!hidden && back.workspace!.stories.map(\.id) == [a] && !back.hasLocalChanges)
    try await back.leaveStory(a)
    let local = add(back, "Story-D")
    try await back.updateStories(back.sync, adding: [local])
    precondition(back.sync.storyIDs == [local] && !back.sync.paused)
    let latest = try catalog(back)
    precondition(Set(latest.directory.stories.map(\.id)) == [a,b,c,local])
    let oldClient = client("old-format")
    let original = try host.syncService.open(host.root, address)
    let raw = try host.query("shared")
    let legacy = try original.push(Vault.seal(raw, password: pass), base: try original.readSnapshot()["head"]!)
    let localE = add(oldClient, "Story-E")
    do {
      try await oldClient.updateStories(SyncInfo(address: address), adding: [localE], password: pass, expected: legacy)
      fatalError("Converted legacy data without notifying the user")
    } catch is LegacyConversion {}
    let untouched = try original.remoteHead()
    precondition(untouched == legacy && oldClient.connections.isEmpty)
    try await oldClient.updateStories(SyncInfo(address: address), adding: [localE], password: pass,
      expected: legacy, allowConversion: true)
    let migrated = try catalog(oldClient)
    precondition(!migrated.isLegacy && oldClient.sync.storyIDs == [localE])
    let restored = try migrated.content([c], git: original, password: pass)
    precondition(restored.json == raw)
    // Two stories in one repository must keep independent local edits, unread
    // remote changes and merge bases, including across a restart.
    let editor = client("editor")
    let left = add(editor, "Left"), right = add(editor, "Right")
    let privateStory = add(editor, "Private")
    try await editor.updateStories(SyncInfo(address: address), adding: [left, right], password: pass)
    precondition(editor.currentStoryTarget == nil)
    let peer = client("peer")
    try await peer.updateStories(SyncInfo(address: address), joining: [left, right], password: pass)
    peer.select(left)
    task(peer, "incoming left")
    try await peer.updateStories(peer.sync, only: left)
    let leftRevision = try catalog(peer).directory.stories.first { $0.id == left }!.revision
    editor.select(left)
    task(editor, "unsent left")
    editor.select(right)
    task(editor, "manual right")
    await editor.updateStory(editor.currentStoryTarget!)
    let notFetched = try !has(editor, leftRevision)
    let saved = try peer.syncService.load(root: peer.root, address: address, password: pass)
    let beforeLeft = try editor.query("repos")
    precondition(notFetched && !beforeLeft.contains("incoming left") && beforeLeft.contains("unsent left"))
    precondition(saved.content.contains("manual right") && !saved.content.contains("unsent left"))
    precondition(editor.hasLocalChanges && editor.hasSyncUpdate && editor.sync.incomingStoryIDs == [left])
    precondition(!editor.currentStoryHasUpdate && !editor.hasAvatarNotification)
    editor.select(left)
    precondition(editor.currentStoryHasUpdate)
    editor.select(right)
    precondition(!editor.currentStoryHasUpdate)
    precondition(editor.updatingStory == nil && !editor.busy && editor.toast?.kind == .success)
    let reboot = client("editor")
    await reboot.checkForUpdates()
    precondition(reboot.hasSyncUpdate && reboot.hasLocalChanges)
    reboot.select(left)
    await reboot.updateStory(reboot.currentStoryTarget!)
    let afterLeft = try reboot.query("repos")
    precondition(afterLeft.contains("incoming left") && afterLeft.contains("unsent left"))
    precondition(!reboot.hasLocalChanges && !reboot.hasSyncUpdate && !reboot.currentStoryHasUpdate && reboot.error == nil)

    let idle = client("editor", delay: .milliseconds(800))
    let start = idle.sync.head
    task(idle, "first edit")
    try await Task.sleep(for: .milliseconds(500))
    task(idle, "last edit")
    idle.select(right)
    try await Task.sleep(for: .milliseconds(500))
    precondition(!idle.busy && idle.sync.head == start && idle.hasLocalChanges)
    let limit = ContinuousClock.now.advanced(by: .seconds(15))
    while !idle.busy && idle.hasLocalChanges && ContinuousClock.now < limit {
      try await Task.sleep(for: .milliseconds(10))
    }
    precondition(idle.updatingStory?.id == left && idle.toast?.kind == .progress)
    while idle.busy && ContinuousClock.now < limit { try await Task.sleep(for: .milliseconds(20)) }
    precondition(!idle.busy && !idle.hasLocalChanges && idle.sync.head != start && idle.workspace?.space.storyID == right)
    let resultAfterIdle = try peer.syncService.load(root: peer.root, address: address, password: pass)
    precondition(resultAfterIdle.content.contains("first edit") && resultAfterIdle.content.contains("last edit"))
    idle.select(privateStory)
    task(idle, "private edit")
    try await Task.sleep(for: .milliseconds(950))
    let still = try catalog(peer)
    precondition(idle.currentStoryTarget == nil && still.head == resultAfterIdle.head && !idle.busy)
    idle.select(right)
    keys.remove(address)
    task(idle, "locked pending change")
    let timeout = ContinuousClock.now.advanced(by: .seconds(5))
    while idle.toast?.kind != .warning && ContinuousClock.now < timeout {
      try await Task.sleep(for: .milliseconds(20))
    }
    let locked = try catalog(peer)
    precondition(idle.toast?.kind == .warning && idle.error == nil && idle.panel == nil && !idle.busy)
    precondition(idle.hasLocalChanges && locked.head == still.head)
    await idle.updateStory(idle.currentStoryTarget!, password: pass)
    precondition(!idle.hasLocalChanges && keys.read(address) == pass && idle.toast?.kind == .success)
    // Both clients use a temporary encrypted repository. Change an unrelated field
    // on the receiving client before merging a story-wide tag edit.
    let writer = client("editor")
    writer.select(right)
    peer.select(right)
    let preset = writer.workspace!.tagChoices().first { $0.name == L("工作") }!
    let keep = TaskTag(name: "Retain", color: "pink")
    let rename = TaskTag(name: "Shared review", color: "teal")
    precondition(writer.change("new", [
      "name": "Shared card", "day": "2027-01-01", "tags": [preset.fields, keep.fields],
    ]))
    let taskID = writer.workspace!.space.tasks[0].id
    try await writer.updateStories(writer.sync, only: right)
    try await peer.updateStories(peer.sync, only: right)
    var card = peer.workspace!.space.tasks.first { $0.id == taskID }!
    card.notes = "From the other client"
    precondition(peer.saveTask(card))
    precondition(writer.manageTag(TagChange(target: writer.workspace!.tagTarget(preset), replacement: rename)))
    precondition(writer.hasLocalChanges)
    try await writer.updateStories(writer.sync, only: right)
    try await peer.updateStories(peer.sync, only: right)
    let mergedCard = peer.workspace!.space.tasks.first { $0.id == taskID }!
    precondition(mergedCard.tags == [rename, keep] && mergedCard.notes == card.notes)
    precondition(!peer.workspace!.tagChoices().contains(preset))
    precondition(peer.manageTag(TagChange(target: peer.workspace!.tagTarget(rename), replacement: nil)))
    try await peer.updateStories(peer.sync, only: right)
    try await writer.updateStories(writer.sync, only: right)
    let received = writer.workspace!.space.tasks.first { $0.id == taskID }!
    precondition(received.tags == [keep] && received.notes == card.notes && !writer.hasLocalChanges)
    precondition(!writer.workspace!.tagChoices().contains(rename) && !writer.workspace!.tagChoices().contains(preset))
    writer.select(left)
    precondition(writer.workspace!.tagChoices().contains(preset))
    do {
      // Two independent workspaces share only the encrypted directory, not local preferences.
      let alice = GitHubMember(id: 711, login: "alice"), bob = GitHubMember(id: 712, login: "bob")
      let aliasRepo = try GitHubRepository(address)
      func signedClient(_ key: String, _ member: GitHubMember) -> Store {
        let user = client("nickname-" + key)
        user.profile.browserAccount = member
        user.profile.browserRepositoryAccess = true
        user.profile.browserCollaborationAccess = true
        user.profile.directory = MemberDirectory(path: aliasRepo.path, viewer: member, members: [alice, bob],
          fetched: Date(), usesBrowserAuthorization: true)
        return user
      }
      let originalDirectory = try catalog(peer)
      let aUser = client("nickname-one"), bUser = client("nickname-two")
      for person in [aUser, bUser] {
        try await person.updateStories(SyncInfo(address: address), joining: [right], password: pass)
      }
      let one = signedClient("one", alice), two = signedClient("two", bob)
      precondition(one.profile.localAuthor?.github == alice)
      try one.setRepositoryName("Old local name", for: address)
      try await one.updateStories(one.sync, only: right)
      let untouched = try catalog(one)
      precondition(untouched.directory.signatures == nil && untouched.head == originalDirectory.head)
      let contentBefore = try one.query("repos")
      do {
        try one.setRepositoryName("wrong user", for: address, sharingAs: bob)
        fatalError("Shared under a different account")
      } catch is Issue {}
      try one.setRepositoryName("阿梨", for: address, sharingAs: alice)
      let author = ChangeAuthor(github: alice, localName: nil)
      let localAuthor = ChangeAuthor(github: nil, localName: "原始署名")
      precondition(one.displayName(alice) == "阿梨")
      precondition(one.assigneeLabels([alice, bob]) == "阿梨" + L("、") + "@bob")
      precondition(one.profile.displayName(author, for: aliasRepo) == "阿梨")
      precondition(one.profile.displayName(localAuthor, for: aliasRepo) == localAuthor.label)
      precondition(one.profile.displayName(alice, for: nil) == "@alice")
      let restored = signedClient("one", alice)
      precondition(restored.pendingSignature(for: address)?.name == "阿梨")
      precondition(restored.displayName(alice) == "阿梨")
      restored.profile.browserAccount = bob
      precondition(restored.pendingSignature(for: address) == nil)
      precondition(restored.profile.displayName(alice, for: aliasRepo) == "@alice")
      restored.profile.browserAccount = alice
      try await restored.updateStories(restored.sync, only: right)
      let names = try catalog(two)
      let unchanged = try restored.query("repos")
      precondition(names.head != untouched.head && names.directory.signatures == ["711": "阿梨"])
      precondition(unchanged == contentBefore && restored.pendingSignature(for: address) == nil)
      precondition(names.directory.stories.map(\.revision) == untouched.directory.stories.map(\.revision))
      await two.checkForUpdates()
      precondition(!two.currentStoryHasUpdate && !two.hasSyncUpdate && !two.hasLocalChanges)
      precondition(two.profile.displayNames(for: aliasRepo)["711"] == "阿梨")
      precondition(two.profile.displayName(author, for: aliasRepo) == "阿梨")
      try two.setRepositoryName("小柏", for: address, sharingAs: bob)
      try await two.updateStories(two.sync, only: right)
      await restored.checkForUpdates()
      let visible = restored.profile.displayNames(for: aliasRepo)
      precondition(visible == ["711": "阿梨", "712": "小柏"])
      let choices = AssigneeChoice.rows(directory: restored.assigneeDirectory, names: visible, selection: [], search: "")
      precondition(choices.map(\.label) == ["阿梨", "小柏"] && choices.map(\.member) == [alice, bob])
      let other = try GitHubRepository("Other/Separate")
      precondition(restored.profile.displayNames(for: other).isEmpty)
      precondition(restored.profile.displayName(alice, for: other) == "@alice")
      precondition(restored.profile.displayName(bob, for: other) == "@bob")
      try two.setRepositoryName("伯明", for: address, sharingAs: bob)
      try await two.updateStories(two.sync, only: right)
      await restored.checkForUpdates()
      let offline = client("nickname-one")
      precondition(offline.profile.displayNames(for: aliasRepo)["712"] == "伯明")
      precondition(!offline.currentStoryHasUpdate)
      print("Encrypted repository signatures, ID matching, explicit consent, renamed peers, offline cache and badge isolation passed")
    }
    print("Encrypted story tag updates and removal preserve concurrent notes and unrelated tasks")
    print("Current-story update, independent bases and badges, idle coalescing, switching and private isolation passed")
    print("Story notifications ignore unrelated revisions, retain unread edits and follow exits across restarts")
    print("Selective Git transfers, local association, single-action merge, leave, rejoin and legacy migration passed")
  }
}
