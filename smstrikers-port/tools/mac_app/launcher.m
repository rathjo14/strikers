#import <Cocoa/Cocoa.h>
#include <dlfcn.h>
#include <sys/stat.h>

// Show the launcher before touching any external data or loading Match Lab.
static int runLab(BOOL test) {
    NSString *library = [NSBundle.mainBundle.privateFrameworksPath stringByAppendingPathComponent:@"MatchRuntime.dylib"];
    void *handle = dlopen(library.fileSystemRepresentation, RTLD_NOW | RTLD_GLOBAL);
    int (*start)(BOOL) = handle ? dlsym(handle, "runLab") : NULL;
    if (!start) {
        fprintf(stderr, "Unable to load Match Lab: %s\n", dlerror());
        return 1;
    }
    return start(test);
}

static NSString *const discKey = @"GameDataPath";

@interface Launcher : NSObject <NSApplicationDelegate, NSWindowDelegate>
@property(strong) NSWindow *window;
@property(strong) NSTextField *status;
@property(strong) NSButton *choose, *play;
@property(copy) NSString *disc;
@property BOOL busy;
@property pid_t game;
@end

@implementation Launcher

- (void)show {
    if (self.window.miniaturized) [self.window deminiaturize:nil];
    [self.window makeKeyAndOrderFront:nil];
    NSLog(@"Strikers launcher window %ld visible %d", (long)self.window.windowNumber, self.window.visible);
    if (!NSApp.active) [NSApp activateIgnoringOtherApps:YES];
}

- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)visible {
    [self show];
    return NO;
}

- (void)applicationDidFinishLaunching:(NSNotification *)note {
    // Finish handling Finder's open event before asking AppKit for a window.
    [self performSelector:@selector(buildWindow) withObject:nil afterDelay:0];
}

- (void)buildWindow {
    NSLog(@"Preparing the Strikers launcher");
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 500, 200)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"Strikers Launcher";
    self.window.delegate = self;
    self.window.releasedWhenClosed = NO;
    self.window.restorable = NO;
    NSView *view = self.window.contentView;
    NSLog(@"Preparing launcher controls");
    NSString *iconFile = [NSBundle.mainBundle pathForResource:@"strikers" ofType:@"icns"];
    NSImageView *icon = [NSImageView imageViewWithImage:[[NSImage alloc] initWithContentsOfFile:iconFile]];
    icon.frame = NSMakeRect(22, 85, 84, 84);
    [view addSubview:icon];
    NSTextField *title = [NSTextField labelWithString:@"Strikers"];
    title.font = [NSFont boldSystemFontOfSize:23];
    title.frame = NSMakeRect(122, 142, 340, 32);
    [view addSubview:title];
    self.status = [NSTextField wrappingLabelWithString:@""];
    self.status.frame = NSMakeRect(122, 70, 350, 64);
    self.status.textColor = NSColor.secondaryLabelColor;
    [view addSubview:self.status];

    NSButton *quit = [NSButton buttonWithTitle:@"Quit" target:NSApp action:@selector(terminate:)];
    quit.frame = NSMakeRect(16, 18, 82, 36);
    [view addSubview:quit];
    self.choose = [NSButton buttonWithTitle:@"Choose Disc…" target:self action:@selector(pick:)];
    self.choose.frame = NSMakeRect(218, 18, 146, 36);
    [view addSubview:self.choose];
    self.play = [NSButton buttonWithTitle:@"Play" target:self action:@selector(playGame:)];
    self.play.frame = NSMakeRect(364, 18, 118, 36);
    [view addSubview:self.play];
    NSString *provided = NSProcessInfo.processInfo.environment[@"STRIKERS_DATA"];
    self.disc = provided ?: [NSUserDefaults.standardUserDefaults stringForKey:discKey];
    [self updateDisc];
    NSLog(@"Presenting the Strikers launcher");
    [self.window center];
    [self show];
    NSMenu *menu = [[NSMenu alloc] initWithTitle:@"Main Menu"];
    NSMenuItem *item = [menu addItemWithTitle:@"Strikers Launcher" action:NULL keyEquivalent:@""];
    item.submenu = [[NSMenu alloc] initWithTitle:@"Strikers Launcher"];
    [item.submenu addItemWithTitle:@"Quit Strikers Launcher" action:@selector(terminate:) keyEquivalent:@"q"];
    NSApp.mainMenu = menu;
    if (provided.length) [self playGame:nil];
}

- (void)updateDisc {
    self.status.stringValue = self.disc.length
        ? [NSString stringWithFormat:@"Ready to play\n%@", self.disc.lastPathComponent]
        : @"Choose your existing game disc image or extracted files folder. Strikers will remember it for next time.";
    self.play.enabled = self.disc.length > 0;
    self.choose.keyEquivalent = self.play.enabled ? @"" : @"\r";
    self.play.keyEquivalent = self.play.enabled ? @"\r" : @"";
}

- (void)pick:(id)sender {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.message = @"Choose your .iso, .gcm, .ciso or .gcz disc image or the extracted files folder.";
    panel.prompt = @"Select";
    panel.canChooseDirectories = YES;
    panel.canChooseFiles = YES;
    panel.allowsMultipleSelection = NO;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse response) {
        if (response != NSModalResponseOK) return;
        NSString *path = panel.URL.path;
        BOOL folder = NO;
        if (![NSFileManager.defaultManager fileExistsAtPath:path isDirectory:&folder] ||
            !(folder ? [path.lastPathComponent.lowercaseString isEqual:@"files"] :
                [@[@"iso", @"gcm", @"ciso", @"gcz"] containsObject:path.pathExtension.lowercaseString])) {
            self.status.stringValue = @"Select the disc image inside your old folder, or the folder named files.";
            return;
        }
        self.disc = path;
        [NSUserDefaults.standardUserDefaults setObject:path forKey:discKey];
        [self updateDisc];
    }];
}

- (void)playGame:(id)sender {
    if (self.game) {
        NSRunningApplication *app = [NSRunningApplication runningApplicationWithProcessIdentifier:self.game];
        if (![app activateWithOptions:NSApplicationActivateIgnoringOtherApps])
            self.status.stringValue = @"Waiting for the game window. Check for a macOS prompt.";
        return;
    }
    if (self.busy || !self.disc.length) return;
    self.busy = YES;
    self.choose.enabled = self.play.enabled = NO;
    self.status.stringValue = @"Opening Match Lab…\nCheck for a Keychain prompt if asked.";
    setenv("STRIKERS_DATA", self.disc.fileSystemRepresentation, 1);
    NSThread *worker = [[NSThread alloc] initWithBlock:^{
        @autoreleasepool {
            int code = runLab(NO);
            dispatch_async(dispatch_get_main_queue(), ^{
                self.busy = NO;
                self.game = 0;
                if (!code) [NSApp terminate:nil];
                else {
                    self.status.stringValue = code == 2 ? @"Match Lab is already open. Quit the other game, then reopen this launcher."
                        : code == 3 ? @"Couldn’t read your saved sign-in. Unlock your login Keychain and reopen the launcher."
                        : code == 4 ? @"The game closed unexpectedly. Reopen the launcher and check the selected disc."
                        : @"Couldn’t load Match Lab. Quit and reopen the complete launcher from Applications.";
                    self.play.enabled = NO;
                    [self show];
                }
            });
        }
    }];
    worker.stackSize = 8 * 1024 * 1024;
    [worker start];
}

- (BOOL)windowShouldClose:(NSWindow *)sender {
    [NSApp terminate:nil];
    return NO;
}

- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    if (self.game) {
        self.status.stringValue = @"Quit the game first. Match Lab will finish saving and close the launcher.";
        [self show];
        return NSTerminateCancel;
    }
    return NSTerminateNow;
}
@end

// Called from the worker only after the game process has actually started.
__attribute__((visibility("default"))) void StrikersGameStarted(int pid) {
    dispatch_async(dispatch_get_main_queue(), ^{
        Launcher *launcher = (Launcher *)NSApp.delegate;
        launcher.game = pid;
        launcher.status.stringValue = @"Match Lab is ready. The game opens in a separate window.";
        launcher.play.title = @"Show Game";
        launcher.play.enabled = YES;
    });
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        umask(0077);
        if (argc == 2 && !strcmp(argv[1], "--self-test")) return runLab(YES);
        NSLog(@"Starting the Strikers launcher");
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        __attribute__((objc_precise_lifetime)) Launcher *launcher = [Launcher new];
        NSApp.delegate = launcher;
        [NSApp run];
    }
    return 0;
}
