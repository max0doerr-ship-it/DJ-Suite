// A stand-in for Serato on a Mac, for installer/test_mac.py: a real window that takes real key presses,
// and does what Serato does with the ones Setwing uses. It keeps its lists in a master.sqlite shaped like
// Serato's. Every key it gets goes into the log file.   "Serato DJ Pro" <master.sqlite> <log>
// SIGUSR1 puts its window in the Dock, SIGUSR2 hides it.
#import <Cocoa/Cocoa.h>
#import <sqlite3.h>

static NSString *text = @"", *logFile;
static NSMutableArray<NSNumber *> *shown;
static NSInteger at = 0;
static BOOL inSearch = NO;
static sqlite3 *db;
static NSTextField *label;

static void note(NSString *line) {
    NSFileHandle *f = [NSFileHandle fileHandleForWritingAtPath:logFile];
    [f seekToEndOfFile];
    [f writeData:[[line stringByAppendingString:@"\n"] dataUsingEncoding:NSUTF8StringEncoding]];
    [f closeFile];
}
static void run(NSString *sql) {
    char *err = NULL;
    if (sqlite3_exec(db, sql.UTF8String, NULL, NULL, &err)) note([NSString stringWithFormat:@"SQL %s", err]);
}
static NSString *name(NSInteger asset) {
    sqlite3_stmt *s; NSString *out = @"";
    sqlite3_prepare_v2(db, "SELECT name FROM asset WHERE id = ?", -1, &s, NULL);
    sqlite3_bind_int64(s, 1, asset);
    if (sqlite3_step(s) == SQLITE_ROW) out = @((const char *)sqlite3_column_text(s, 0));
    sqlite3_finalize(s);
    return out;
}
static void selectNow(void) {
    run(@"DELETE FROM selection_asset WHERE assetlist_id = 1");
    if (shown.count) run([NSString stringWithFormat:@"INSERT INTO selection_asset (assetlist_id, asset_id) VALUES (1, %@)", shown[at]]);
    label.stringValue = [NSString stringWithFormat:@"Search: %@\nSelected: %@", text, shown.count ? name(shown[at].integerValue) : @"-"];
}
static void search(void) {  // every track with a longer word of the search in its name or artist
    [shown removeAllObjects]; at = 0;
    sqlite3_stmt *s;
    sqlite3_prepare_v2(db, "SELECT id, name || ' ' || artist FROM asset ORDER BY id", -1, &s, NULL);
    while (sqlite3_step(s) == SQLITE_ROW) {
        NSString *n = [@((const char *)sqlite3_column_text(s, 1)) lowercaseString];
        for (NSString *w in [text.lowercaseString componentsSeparatedByString:@" "])
            if (w.length > 3 && [n containsString:w]) { [shown addObject:@(sqlite3_column_int64(s, 0))]; break; }
    }
    sqlite3_finalize(s);
    sqlite3_prepare_v2(db, "UPDATE assetlist_context SET filter_raw_text = ? WHERE id = 1", -1, &s, NULL);
    sqlite3_bind_text(s, 1, text.UTF8String, -1, SQLITE_TRANSIENT);
    sqlite3_step(s); sqlite3_finalize(s);
    selectNow();
}
static void key(NSEvent *e) {
    NSEventModifierFlags f = e.modifierFlags;
    BOOL cmd = (f & NSEventModifierFlagCommand) != 0, shift = (f & NSEventModifierFlagShift) != 0;
    NSString *c = e.charactersIgnoringModifiers.lowercaseString;
    if (cmd) {  // like Cocoa's own menus: with Command, a keyboard can have letters it doesn't have without
        NSString *with = e.characters.lowercaseString;
        if (with.length && [with characterAtIndex:0] < 128) c = with;
    }
    unichar u = c.length ? [c characterAtIndex:0] : 0;
    note([NSString stringWithFormat:@"KEY %@%@%@", cmd ? @"cmd+" : @"", shift ? @"shift+" : @"",
          u > 32 && u < 127 ? c : [NSString stringWithFormat:@"#%d", e.keyCode]]);
    if (cmd && [c isEqual:@"q"]) { note(@"QUIT"); exit(0); }
    if (cmd && [c isEqual:@"f"]) inSearch = YES;
    else if (cmd && [c isEqual:@"v"] && inSearch) {
        text = [[NSPasteboard generalPasteboard] stringForType:NSPasteboardTypeString] ?: @"";
        note([@"SEARCH " stringByAppendingString:text]);
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC / 3), dispatch_get_main_queue(), ^{ search(); });
    } else if (cmd && [c isEqual:@"p"] && !inSearch && shown.count) {
        note([@"PREPARE " stringByAppendingString:name(shown[at].integerValue)]);
        run([NSString stringWithFormat:@"INSERT INTO container_asset (asset_id, location_container_id, list_order) "
             "SELECT %@, 190, count(*) + 1 FROM container_asset", shown[at]]);
    } else if (e.keyCode == 48) inSearch = !inSearch;
    else if (e.keyCode == 51 && inSearch) { text = @""; note(@"CLEARED"); search(); }
    else if ((e.keyCode == 125 || e.keyCode == 126) && shown.count) {
        at = MAX(0, MIN((NSInteger)shown.count - 1, at + (e.keyCode == 125 ? 1 : -1)));
        selectNow();
    } else if ((e.keyCode == 123 || e.keyCode == 124) && shift && shown.count)
        note([NSString stringWithFormat:@"LOAD %d %@", e.keyCode == 123 ? 1 : 2, name(shown[at].integerValue)]);
}
static dispatch_source_t on(int sig, dispatch_block_t what) {
    signal(sig, SIG_IGN);
    dispatch_source_t s = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, sig, 0, dispatch_get_main_queue());
    dispatch_source_set_event_handler(s, what);
    dispatch_resume(s);
    return s;
}
int main(int argc, char **argv) {
    @autoreleasepool {
        logFile = @(argv[2]);
        shown = [NSMutableArray new];
        sqlite3_open(argv[1], &db);
        sqlite3_busy_timeout(db, 3000);
        NSApplication *app = [NSApplication sharedApplication];
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        NSWindow *w = [[NSWindow alloc] initWithContentRect:NSMakeRect(100, 100, 700, 400)
            styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskClosable
            backing:NSBackingStoreBuffered defer:NO];
        w.title = @"Serato DJ Pro";
        label = [NSTextField labelWithString:@"Stand-in for Serato"];
        label.frame = NSMakeRect(20, 200, 660, 80);
        [w.contentView addSubview:label];
        [w makeKeyAndOrderFront:nil];
        [NSEvent addLocalMonitorForEventsMatchingMask:NSEventMaskKeyDown handler:^NSEvent *(NSEvent *e) { key(e); return nil; }];
        __block id a = on(SIGUSR1, ^{ [w miniaturize:nil]; }), b = on(SIGUSR2, ^{ [app hide:nil]; });
        [app activateIgnoringOtherApps:YES];
        note(@"READY");
        [app run];
        (void)a; (void)b;
    }
    return 0;
}
