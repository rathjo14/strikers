#import <Cocoa/Cocoa.h>

// Check the actual on-screen window by PID, without reading its title or
// capturing the screen. CI has no Accessibility or Screen Recording grant.
static BOOL visible(pid_t pid) {
    NSArray *windows = CFBridgingRelease(CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID));
    for (NSDictionary *entry in windows) {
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
        if (app.finishedLaunching && app.activationPolicy == NSApplicationActivationPolicyRegular &&
            visible(app.processIdentifier) == shown) return YES;
    }
    return NO;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
        NSWorkspace *ws = NSWorkspace.sharedWorkspace;
        NSError *error = nil;
        NSRunningApplication *app = [ws launchApplicationAtURL:url options:NSWorkspaceLaunchNewInstance
            configuration:@{} error:&error];
        if (!app) {
            NSLog(@"Launch Services failed %@", error);
            return 1;
        }
        BOOL shown = waitFor(app, YES);
        BOOL hidden = shown && [app hide] && waitFor(app, NO);
        BOOL reopened = hidden && [ws openURL:url] && waitFor(app, YES);
        NSLog(@"Regular Dock app, visible window %d, hidden %d, reopened %d", shown, hidden, reopened);
        [app terminate];
        for (int i=0; i<50 && !app.terminated; i++)
            [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
        if (!app.terminated) {
            [app forceTerminate];
            return 2;
        }
        return reopened ? 0 : 1;
    }
}
