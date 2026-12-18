import Foundation

/// One place a paper's PDF sits (a row of the engine's `locations`).
struct Location: Decodable {
    let path: String
    let context: String?
    let slug: String?
    let topic: String?
    let topicOrder: Int?
    let section: String?

    private enum Keys: String, CodingKey { case path, context, slug, topic, topic_order, section }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        path = (try? c.decode(String.self, forKey: .path)) ?? ""
        context = try? c.decode(String.self, forKey: .context)
        slug = try? c.decode(String.self, forKey: .slug)
        topic = try? c.decode(String.self, forKey: .topic)
        topicOrder = try? c.decode(Int.self, forKey: .topic_order)
        section = try? c.decode(String.self, forKey: .section)
    }

    var fileName: String { (path as NSString).lastPathComponent }
}

/// One row of the list: a search result as the engine shapes it (`shape` in
/// web/app.py), decoded straight into typed fields (no dictionaries kept: a
/// library is thousands of these). An answer to a change (new read status, new
/// collections) is merged in place with `apply`, the way the page's
/// `Object.assign(item, done)` does. A field of an unexpected type reads as
/// absent rather than failing the whole list.
final class Item: Decodable {
    private(set) var id = ""
    private(set) var workId: String?
    private(set) var citekey: String?
    private(set) var title: String?
    private(set) var authors: [String] = []
    private(set) var year: Int?
    private(set) var venue: String?
    private(set) var venueLabel: String?
    private(set) var abbr: String?
    private(set) var kind: String?
    private(set) var status: String?
    private(set) var tags: [String] = []
    private(set) var userTags: [String] = []
    /// The engine's description, kept only for a PDF that is not a work yet
    /// (a work's is read with the work, when the detail pane shows it).
    private(set) var about: String?
    private(set) var hasNote = false
    private(set) var marks = 0
    private(set) var markedPages = 0
    private(set) var bibKeys: [String: String] = [:]
    private(set) var collections: [String] = []
    private(set) var ownCollections: [String] = []
    private(set) var readStatus: String?
    private(set) var readSource: String?
    private(set) var queued: String?
    private(set) var queueNote: String?
    private(set) var queueFor: String?
    private(set) var queuePriority: String?
    private(set) var readAt: String?
    private(set) var added: String?
    private(set) var modified: String?
    private(set) var inRefs: String?
    private(set) var addedAt: Double?
    private(set) var modifiedAt: Double?
    private(set) var inRefsAt: Double?
    private(set) var why: String?            // Haiku's reason for a pick
    private(set) var match: String?          // words | meaning | both
    private(set) var locations: [Location] = []
    /// The item's position in the engine's answer: the search's own ranking.
    var rank = 0

    private enum Keys: String, CodingKey {
        case id, work_id, citekey, title, authors, year, venue, venue_label, abbr, kind, status, tags, user_tags, description,
             has_note, marks, marked_pages, bib_keys, collections, own_collections, read_status, read_source, queued, queue_note,
             queue_for, queue_priority, read_at, added, modified, in_refs, added_at, modified_at, in_refs_at, why, match, locations
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        func text(_ key: Keys) -> String? {
            guard let value = try? c.decode(String.self, forKey: key), !value.isEmpty else { return nil }
            return value
        }
        func list(_ key: Keys) -> [String] { (try? c.decode([String].self, forKey: key)) ?? [] }
        id = text(.id) ?? ""
        workId = text(.work_id); citekey = text(.citekey); title = text(.title)
        authors = list(.authors)
        year = try? c.decode(Int.self, forKey: .year)
        venue = text(.venue); venueLabel = text(.venue_label); abbr = text(.abbr); kind = text(.kind); status = text(.status)
        tags = list(.tags); userTags = list(.user_tags)
        about = workId == nil ? text(.description) : nil
        hasNote = (try? c.decode(Bool.self, forKey: .has_note)) ?? false
        marks = (try? c.decode(Int.self, forKey: .marks)) ?? 0
        markedPages = (try? c.decode(Int.self, forKey: .marked_pages)) ?? 0
        bibKeys = (try? c.decode([String: String].self, forKey: .bib_keys)) ?? [:]
        collections = list(.collections); ownCollections = list(.own_collections)
        readStatus = text(.read_status); readSource = text(.read_source)
        queued = text(.queued); queueNote = text(.queue_note); queueFor = text(.queue_for); queuePriority = text(.queue_priority)
        readAt = text(.read_at); added = text(.added); modified = text(.modified); inRefs = text(.in_refs)
        addedAt = try? c.decode(Double.self, forKey: .added_at)
        modifiedAt = try? c.decode(Double.self, forKey: .modified_at)
        inRefsAt = try? c.decode(Double.self, forKey: .in_refs_at)
        why = text(.why); match = text(.match)
        locations = (try? c.decode([Location].self, forKey: .locations)) ?? []
    }

    /// Merge the engine's answer to a change: only the fields it names.
    func apply(_ patch: JSONDict) {
        func text(_ value: Any) -> String? { (value as? String).flatMap { $0.isEmpty ? nil : $0 } }
        for (key, value) in patch {
            switch key {
            case "read_status": readStatus = text(value)
            case "read_source": readSource = text(value)
            case "queued": queued = text(value)
            case "queue_note": queueNote = text(value)
            case "queue_for": queueFor = text(value)
            case "queue_priority": queuePriority = text(value)
            case "read_at": readAt = text(value)
            case "collections": collections = value as? [String] ?? []
            case "own_collections": ownCollections = value as? [String] ?? []
            case "tags": tags = value as? [String] ?? []
            case "user_tags": userTags = value as? [String] ?? []
            case "has_note": hasNote = value as? Bool ?? hasNote
            default: break
            }
        }
    }

    var isQueued: Bool { queued != nil }
    var hasPDF: Bool { !locations.isEmpty }

    /// "Smith, Jones" or "Smith et al." for more than three.
    var authorsShort: String {
        if authors.isEmpty { return "" }
        return authors.count > 3 ? "\(authors[0]) et al." : authors.joined(separator: ", ")
    }

    /// A short name for a paper, for a menu's title or a confirmation.
    var shortTitle: String {
        let who = authors.isEmpty ? "" : "\(authorsShort) (\(year.map(String.init) ?? "n.d.")) "
        return who + (title ?? locations.first?.fileName ?? "")
    }
}

/// The engine's answer to a search, decoded off the main thread.
struct SearchAnswer: Decodable {
    let items: [Item]
    let asked: Bool
    let message: String?
    let error: String?

    private enum Keys: String, CodingKey { case items, asked, message, error }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        items = (try? c.decode([Item].self, forKey: .items)) ?? []
        asked = (try? c.decode(Bool.self, forKey: .asked)) ?? false
        message = try? c.decode(String.self, forKey: .message)
        error = try? c.decode(String.self, forKey: .error)
        for (n, item) in items.enumerated() { item.rank = n }
    }
}

/// A course or project as the sidebar lists it (collection.listing).
struct CollectionInfo {
    let d: JSONDict
    var name: String { d["name"] as? String ?? "" }
    var kind: String { d["kind"] as? String ?? "project" }
    var term: String? { (d["term"] as? String).flatMap { $0.isEmpty ? nil : $0 } }
    var works: Int { d["works"] as? Int ?? 0 }
    var shared: Bool { d["shared"] as? Bool ?? false }
    var hidden: Bool { d["hidden"] as? Bool ?? false }
    var implicit: Bool { d["implicit"] as? Bool ?? false }
    var fromFolders: Bool { (d["from_folders"] as? Bool ?? false) || ((d["from_folders"] as? Int ?? 0) > 0) }
    var folder: String? { (d["folder"] as? String).flatMap { $0.isEmpty ? nil : $0 } }
    var bibFile: String? { (d["bib_file"] as? String).flatMap { $0.isEmpty ? nil : $0 } }
    var label: String? { d["label"] as? String }
    var order: Double? { (d["order"] as? NSNumber)?.doubleValue }
    /// Its place among the pins: the engine sends a number for a pinned one, null otherwise.
    var pinnedOrder: Double? { pinned ? (d["pinned"] as? NSNumber)?.doubleValue : nil }
    var pinned: Bool {
        guard let value = d["pinned"] as? NSNumber else { return false }
        // A JSON true/false arrives as a boolean NSNumber; any plain number is a place among the pins.
        return CFGetTypeID(value) == CFBooleanGetTypeID() ? value.boolValue : true
    }
    var createdAt: Double? { (d["created_at"] as? NSNumber)?.doubleValue }
    var usedAt: Double? { (d["used_at"] as? NSNumber)?.doubleValue }
    var top: String { String(name.split(separator: "/").first ?? "") }
    var isCourse: Bool { kind == "course" }
}

/// "2026-fall" as a number that sorts terms in time (no term sorts last).
func termRank(_ term: String?) -> Double {
    guard let term, !term.isEmpty else { return .infinity }
    let parts = term.split(separator: "-")
    let seasons = ["winter": 0.0, "spring": 1, "summer": 2, "fall": 3]
    let year = Double(parts.first ?? "") ?? 0
    return year * 4 + (parts.count > 1 ? seasons[String(parts[1])] ?? 0 : 0)
}

/// The library proxy in front of a page's address (settings: `library_proxy`).
func proxyURL(_ proxy: String, _ url: String) -> String {
    guard !proxy.isEmpty, !url.isEmpty else { return url }
    if proxy.lowercased().hasSuffix("qurl=") {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-_.~")
        return proxy + (url.addingPercentEncoding(withAllowedCharacters: allowed) ?? url)
    }
    return proxy + url
}
