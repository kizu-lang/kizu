import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";
import {
  LanguageClient,
  LanguageClientOptions,
  ServerOptions
} from "vscode-languageclient/node";

let client: LanguageClient | undefined;
let sourceWatcher: vscode.FileSystemWatcher | undefined;
let lifecycle: Promise<void> = Promise.resolve();

function enqueueLifecycle(action: () => Promise<void>): Promise<void> {
  const run = lifecycle.then(action, action);
  lifecycle = run.then(() => undefined, () => undefined);
  return run;
}

export async function activate(context: vscode.ExtensionContext): Promise<void> {
  const output = vscode.window.createOutputChannel("Kizu Language Server");
  context.subscriptions.push(output);
  context.subscriptions.push(
    vscode.commands.registerCommand("kizu.showLocation", async (uri: string, line: number, character: number) => {
      const position = new vscode.Position(Math.max(0, line), Math.max(0, character));
      await vscode.window.showTextDocument(vscode.Uri.parse(uri), {
        selection: new vscode.Range(position, position)
      });
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("kizu.restartLanguageServer", async () => {
      await restartClient(output);
    })
  );
  context.subscriptions.push(
    vscode.commands.registerCommand("kizu.runFile", async (targetUri?: string | vscode.Uri) => {
      await runTargetFile("run", targetUri);
    })
  );
  context.subscriptions.push(
    vscode.commands.registerCommand("kizu.testFile", async (targetUri?: string | vscode.Uri, testName?: string) => {
      await runTargetFile("test", targetUri, testName);
    })
  );
  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration(async event => {
      if (event.affectsConfiguration("kizu.cli.path") || event.affectsConfiguration("kizu.cli.libDir")) {
        await restartClient(output);
      }
    })
  );

  await enqueueLifecycle(() => startClientUnlocked(output));
}

export async function deactivate(): Promise<void> {
  await enqueueLifecycle(() => stopClientUnlocked());
}

async function restartClient(output: vscode.OutputChannel): Promise<void> {
  await enqueueLifecycle(async () => {
    try {
      await stopClientUnlocked();
    } catch {
    }
    await startClientUnlocked(output);
  });
}

async function startClientUnlocked(output: vscode.OutputChannel): Promise<void> {
  if (client || sourceWatcher) {
    try {
      await stopClientUnlocked();
    } catch {
    }
  }
  const command = cliCommand();
  if (!validateCLICommand(command)) {
    return;
  }

  const libDir = configuredLibDir();
  const serverEnv: NodeJS.ProcessEnv = { ...process.env };
  if (libDir.length > 0) {
    serverEnv.KIZU_LIB_DIR = libDir;
  }

  const serverOptions: ServerOptions = {
    command,
    args: ["lsp"],
    options: {
      env: serverEnv
    }
  };
  const watcher = vscode.workspace.createFileSystemWatcher("**/{*.kizu,kizu.toml}");
  sourceWatcher = watcher;
  const clientOptions: LanguageClientOptions = {
    documentSelector: [{ scheme: "file", language: "kizu" }],
    outputChannel: output,
    initializationOptions: {
      target: configuredTarget()
    },
    synchronize: {
      configurationSection: "kizu",
      fileEvents: watcher
    }
  };

  const nextClient = new LanguageClient(
    "kizu",
    "Kizu Language Server",
    serverOptions,
    clientOptions
  );
  client = nextClient;
  try {
    await nextClient.start();
  } catch (error) {
    if (client === nextClient) {
      client = undefined;
    }
    if (sourceWatcher === watcher) {
      sourceWatcher = undefined;
    }
    watcher.dispose();
    const detail = error instanceof Error ? error.message : String(error);
    vscode.window.showErrorMessage(
      `Failed to start kizu lsp. Install kizu or set kizu.cli.path. ${detail}`
    );
  }
}

async function stopClientUnlocked(): Promise<void> {
  const running = client;
  const watcher = sourceWatcher;
  client = undefined;
  sourceWatcher = undefined;
  try {
    if (running) {
      await running.stop();
    }
  } finally {
    watcher?.dispose();
  }
}

async function resolveTargetDocument(targetUri?: string | vscode.Uri): Promise<vscode.TextDocument | undefined> {
  if (typeof targetUri === "string" && targetUri.length > 0) {
    const parsed = vscode.Uri.parse(targetUri);
    const existing = vscode.workspace.textDocuments.find(doc => doc.uri.toString() === parsed.toString());
    if (existing) {
      return existing;
    }
    return vscode.workspace.openTextDocument(parsed);
  }
  if (targetUri instanceof vscode.Uri) {
    const existing = vscode.workspace.textDocuments.find(doc => doc.uri.toString() === targetUri.toString());
    if (existing) {
      return existing;
    }
    return vscode.workspace.openTextDocument(targetUri);
  }
  return vscode.window.activeTextEditor?.document;
}

async function runTargetFile(mode: "run" | "test", targetUri?: string | vscode.Uri, testName?: string): Promise<void> {
  const document = await resolveTargetDocument(targetUri);
  if (!document) {
    vscode.window.showErrorMessage("Open a Kizu file before running a Kizu command.");
    return;
  }
  if (document.uri.scheme !== "file") {
    vscode.window.showErrorMessage("Save this Kizu file before running it.");
    return;
  }
  if (document.languageId !== "kizu" && path.extname(document.fileName) !== ".kizu") {
    vscode.window.showErrorMessage("The active editor is not a Kizu file.");
    return;
  }
  if (document.isDirty) {
    const saved = await document.save();
    if (!saved) {
      vscode.window.showErrorMessage("Save this Kizu file before running it.");
      return;
    }
  }

  const command = cliCommand();
  if (!validateCLICommand(command)) {
    return;
  }

  const libDir = configuredLibDir();
  const args: string[] = [mode];
  if (mode === "test" && typeof testName === "string" && testName.length > 0) {
    args.push("--filter", testName);
  }
  args.push(document.fileName);
  const folder = vscode.workspace.getWorkspaceFolder(document.uri);
  const executionOptions: vscode.ProcessExecutionOptions = {
    cwd: folder ? folder.uri.fsPath : path.dirname(document.fileName)
  };
  if (libDir.length > 0) {
    executionOptions.env = { KIZU_LIB_DIR: libDir };
  }
  const execution = new vscode.ProcessExecution(command, args, executionOptions);
  const taskName = mode === "test" ? "Test File" : "Run File";
  const task = new vscode.Task(
    { type: "kizu", mode },
    folder ?? vscode.TaskScope.Workspace,
    taskName,
    "Kizu",
    execution
  );
  task.presentationOptions = {
    reveal: vscode.TaskRevealKind.Always,
    panel: vscode.TaskPanelKind.Shared,
    clear: false
  };
  await vscode.tasks.executeTask(task);
}

function configuredTarget(): string {
  const configured = vscode.workspace
    .getConfiguration("kizu")
    .get<string>("target", "native")
    .trim();
  return configured.length > 0 ? configured : "native";
}

function configuredLibDir(): string {
  const configured = vscode.workspace
    .getConfiguration("kizu.cli")
    .get<string>("libDir", "")
    .trim();
  return configured.length > 0 ? expandHome(configured) : "";
}

function cliCommand(): string {
  const configured = vscode.workspace
    .getConfiguration("kizu.cli")
    .get<string>("path", "kizu")
    .trim();
  if (configured.length === 0) {
    return "kizu";
  }
  return expandHome(configured);
}

function validateCLICommand(command: string): boolean {
  if (!looksLikePath(command)) {
    return true;
  }
  if (fs.existsSync(command)) {
    return true;
  }
  vscode.window.showErrorMessage(`kizu.cli.path does not exist: ${command}`);
  return false;
}

function looksLikePath(command: string): boolean {
  return path.isAbsolute(command) ||
    command.includes("/") ||
    command.includes("\\");
}

function expandHome(input: string): string {
  if (input === "~") {
    return os.homedir();
  }
  if (input.startsWith("~/") || input.startsWith("~" + path.sep)) {
    return path.join(os.homedir(), input.slice(2));
  }
  return input;
}
