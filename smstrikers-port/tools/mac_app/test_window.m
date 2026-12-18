#import <Cocoa/Cocoa.h>

// Check the actual on-screen window by PID, without reading its title or
// capturing the screen. CI has no Accessibility or Screen Recording grant.
static BOOL visible(pid_t pid, BOOL trace) {
    NSArray *windows = CFBridgingRelease(CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID));
    if (trace) NSLog(@"Window server returned %lu windows", (unsigned long)windows.count);
    for (NSDictionary *entry in windows) {
        if (trace && [entry[(id)kCGWindowOwnerPID] intValue] == pid)
            NSLog(@"Window layer %@ bounds %@", entry[(id)kCGWindowLayer], entry[(id)kCGWindowBounds]);
        if ([entry[(id)kCGWindowOwnerPID] intValue] != pid || [entry[(id)kCGWindowLayer] intValue] != 0) continue;
        CGRect rect;
        if (CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)entry[(id)kCGWindowBounds], &rect)
            && rect.size.width >= 480 && rect.size.height >= 180) return YES;
    }
    return NO;
}

static BOOL waitFor(NSRunningApplication *app, BOOL shown) {
    for (int n = 0; n < 100; n++) {
        [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
        if (app.terminated) return NO;
        if (app.activationPolicy == NSApplicationActivationPolicyRegular &&
            visible(app.processIdentifier, NO) == shown) return YES;
    }
    NSLog(@"PID %d launch finished %d policy %ld hidden %d", app.processIdentifier,
          app.finishedLaunching, (long)app.activationPolicy, app.hidden);
    visible(app.processIdentifier, YES);
    return NO;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSApp finishLaunching];
        NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
        NSWorkspace *ws = NSWorkspace.sharedWorkspace;
        NSRunningApplication *app = nil;
        for (int i = 0; i < 100 && !app; ++i) {
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
            app = [NSRunningApplication runningApplicationsWithBundleIdentifier:@"org.smstrikers.port.launcher"].firstObject;
        }
        if (!app) return 1;
        NSLog(@"Launch Services started PID %d", app.processIdentifier);
        BOOL shown = waitFor(app, YES);
        // Give Launch Services time to finish registering the new app. The
        // first frame can be visible before it accepts a hide request.
        BOOL hidden = NO;
        for (int i = 0; shown && !hidden && i < 5; i++) {
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.4]];
            [app hide];
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.4]];
            hidden = !visible(app.processIdentifier, NO);
        }
        BOOL reopened = shown && [ws openURL:url] && waitFor(app, YES);
        NSLog(@"Regular Dock app, visible window %d, hidden %d, reopened %d", shown, hidden, reopened);
        if (!reopened) return 1;
        BOOL requested = [app terminate];
        NSLog(@"Requested Quit %d", requested);
        for (int i=0; i<50 && !app.terminated && !kill(app.processIdentifier, 0); i++)
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
        if (!app.terminated && !kill(app.processIdentifier, 0)) {
            [app forceTerminate];
            return 2;
        }
        return hidden && reopened ? 0 : 1;
    }
}
