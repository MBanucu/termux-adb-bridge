package io.github.mbanucu.termux.devicetest;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import android.util.Log;
import android.view.WindowManager;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;

import io.github.mbanucu.termux.TermuxChecks;
import io.github.mbanucu.termux.TermuxCommand;
import io.github.mbanucu.termux.TermuxContract;
import io.github.mbanucu.termux.TermuxResult;

/**
 * The on-device half of the refusal proof.
 *
 * <p>It is launched by adb or by {@code RefusalProofTest} with a scenario name
 * and writes one JSON document that the host reads. The app consumes the
 * published {@code io.github.mbanucu:termux-run-command:0.1.0} artifact so the
 * proof goes through the released API, not a project dependency.
 *
 * <p>The three refusals are:
 * <ul>
 *   <li>{@code allow_external_off}: Termux refuses before the shell starts and
 *       returns the exact error bundle; the command marker does not appear;</li>
 *   <li>{@code permission_revoked}: Android refuses the service start with a
 *       {@link SecurityException}; {@code trySend()} returns false and
 *       {@code send()} throws;</li>
 *   <li>{@code version_below_supported}: a test-only PackageManager reports
 *       Termux 0.108.0, below the 0.109 result-bundle floor.</li>
 * </ul>
 *
 * <p>The success scenario is the control: with the property on and the
 * permission granted, Termux executes the command and returns a parsed
 * {@code RESULT device_test=ok}.
 */
public final class DeviceTestActivity extends Activity {

    private static final String TAG = "DeviceTestActivity";
    private static final String EXTRA_SCENARIO = "scenario";
    private static final String EXTRA_SCRIPT_B64 = "script_b64";
    private static final String RESULT_FILE = "device-result.json";
    private static final long RESULT_TIMEOUT_MS = 20_000L;

    /**
     * Termux 0.118.3 uses {@code Errno.ERRNO_FAILED}, which is
     * {@code Activity.RESULT_FIRST_USER + 1}, i.e. 2. This is deliberately not
     * the library's success code (-1) and not the "minor failure" code (1).
     */
    public static final int ALLOW_OFF_ERR_CODE = 2;

    /**
     * The exact error bundle Termux 0.118.3 sends for a RUN_COMMAND when the
     * property is off. The {@code %1$s} in the string resource is the API name
     * passed by {@code RunCommandService} ({@code RunCommandService}), and the
     * path is unexpanded by {@code TermuxFileUtils.getUnExpandedTermuxPath}.
     */
    public static final String ALLOW_OFF_ERRMSG =
            "Error Code: `2`\n"
                    + "Error Message:\n"
                    + "```\n"
                    + "RunCommandService requires `allow-external-apps` property "
                    + "to be set to `true` in `~/.termux/termux.properties` file.\n"
                    + "```\n";

    /** {@link TermuxResult#summary()} for the allow-off result. */
    public static final String ALLOW_OFF_SUMMARY = "no RESULT line: Error Code: `2`";

    /** The version the test-only PackageManager reports. */
    public static final String FAKE_OLD_VERSION = "0.108.0";

    /** The first version that answers with a result bundle. */
    public static final String RESULT_FLOOR_VERSION = "0.109.0";

    /**
     * A host-side sentence for the version gate. The library exposes
     * {@code supportsResult}; this sentence is what a host would show, kept in
     * the test host so it cannot be mistaken for a new library API.
     */
    public static final String VERSION_GATE_SENTENCE =
            "Termux 0.108.0 is below 0.109; RUN_COMMAND cannot return a result bundle";

    private final Handler handler = new Handler(Looper.getMainLooper());
    private TextView statusView;
    private boolean finished;
    private String scenario;
    private JSONObject report;
    private Runnable timeout;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        statusView = new TextView(this);
        statusView.setBackgroundColor(Color.WHITE);
        statusView.setTextColor(Color.BLACK);
        statusView.setTextSize(16);
        statusView.setPadding(dp(24), dp(48), dp(24), dp(24));
        statusView.setTextIsSelectable(true);
        setContentView(statusView);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        runScenario(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        runScenario(intent);
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    private void runScenario(Intent intent) {
        handler.removeCallbacksAndMessages(null);
        timeout = null;
        finished = false;
        scenario = intent == null ? null : intent.getStringExtra(EXTRA_SCENARIO);

        try {
            report = baseReport(scenario);
        } catch (JSONException e) {
            Log.e(TAG, "cannot build the report", e);
            return;
        }

        try {
            if (scenario == null || scenario.isEmpty()) {
                fail("missing scenario extra");
                return;
            }
            switch (scenario) {
                case "exec": {
                    String script = decode(intent.getStringExtra(EXTRA_SCRIPT_B64));
                    if (script == null) {
                        fail("exec needs a non-empty script_b64 extra");
                        return;
                    }
                    if (!hasPermission()) return;
                    sendWithResult(script);
                    break;
                }
                case "success": {
                    if (!hasPermission()) return;
                    sendWithResult("printf 'RESULT device_test=ok\\n'");
                    break;
                }
                case "allow_external_off": {
                    if (!hasPermission()) return;
                    sendWithResult("printf 'DEVICE_TEST_COMMAND_RAN\\n'");
                    break;
                }
                case "permission_revoked":
                    recordPermissionRefusal();
                    finishReport();
                    break;
                case "permission_state": {
                    boolean granted = TermuxChecks.hasRunCommandPermission(this);
                    report.put("permissionGranted", granted);
                    addAssertion("permission_reported", true, "granted=" + granted);
                    finishReport();
                    break;
                }
                case "version_below_supported":
                    recordVersionGate();
                    finishReport();
                    break;
                default:
                    fail("unknown scenario: " + scenario);
            }
        } catch (JSONException e) {
            fail("JSON: " + e.getMessage());
        } catch (RuntimeException e) {
            fail(e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    /**
     * Exercises the version gate at the PackageManager boundary. The real
     * Termux is recorded as it is; the 0.108.0 context is only a stub.
     */
    private void recordVersionGate() throws JSONException {
        boolean installed = TermuxChecks.isTermuxInstalled(this);
        String realVersion = TermuxChecks.termuxVersion(this);
        boolean realSupports = TermuxChecks.supportsResult(this);

        FakeTermuxContext old = new FakeTermuxContext(FAKE_OLD_VERSION);
        FakeTermuxContext floor = new FakeTermuxContext(RESULT_FLOOR_VERSION);
        String oldVersion = TermuxChecks.termuxVersion(old);
        boolean oldInstalled = TermuxChecks.isTermuxInstalled(old);
        boolean oldSupports = TermuxChecks.supportsResult(old);
        int oldMinor = TermuxContract.minorOf(oldVersion);
        boolean floorSupports = TermuxChecks.supportsResult(floor);
        String gateSentence = versionGateSentence(old);

        JSONObject observed = new JSONObject();
        observed.put("installed", installed);
        observed.put("realVersion", realVersion);
        observed.put("realSupportsResult", realSupports);
        observed.put("fakeInstalled", oldInstalled);
        observed.put("fakeVersion", oldVersion);
        observed.put("fakeMinor", oldMinor);
        observed.put("fakeSupportsResult", oldSupports);
        observed.put("boundaryVersion", RESULT_FLOOR_VERSION);
        observed.put("boundarySupportsResult", floorSupports);
        observed.put("gateSentence",
                gateSentence == null ? JSONObject.NULL : gateSentence);
        report.put("observed", observed);

        addAssertion("termux_installed", installed, realVersion);
        addAssertion("real_version_supports_result", realSupports,
                "real=" + realVersion + " supportsResult=" + realSupports);
        addAssertion("fake_termux_installed", oldInstalled,
                "fake PackageManager reports " + TermuxContract.PACKAGE);
        addAssertion("fake_version_exact", FAKE_OLD_VERSION.equals(oldVersion),
                "termuxVersion=" + oldVersion);
        addAssertion("fake_minor_exact", oldMinor == 108, "minor=" + oldMinor);
        addAssertion("fake_supports_result_false", !oldSupports,
                "supportsResult=" + oldSupports);
        addAssertion("boundary_supports_result_true", floorSupports,
                RESULT_FLOOR_VERSION + " supportsResult=" + floorSupports);
        addAssertion("gate_sentence_exact",
                VERSION_GATE_SENTENCE.equals(gateSentence),
                gateSentence == null ? "no gate sentence" : gateSentence);
    }

    /**
     * The host sentence for a version below the result floor. Kept here rather
     * than in the library: the library's contract is {@code supportsResult}.
     */
    static String versionGateSentence(android.content.Context context) {
        if (TermuxChecks.supportsResult(context)) return null;
        return "Termux " + TermuxChecks.termuxVersion(context)
                + " is below 0.109; RUN_COMMAND cannot return a result bundle";
    }

    private boolean hasPermission() {
        boolean granted = TermuxChecks.hasRunCommandPermission(this);
        try {
            report.put("permissionGranted", granted);
        } catch (JSONException e) {
            fail("JSON: " + e.getMessage());
            return false;
        }
        if (!granted) {
            fail("missing " + TermuxContract.PERMISSION_RUN_COMMAND
                    + "; run: adb shell pm grant " + getPackageName() + " "
                    + TermuxContract.PERMISSION_RUN_COMMAND);
            return false;
        }
        return true;
    }

    /**
     * The missing-permission refusal is Android's, not Termux's: the service is
     * protected by a dangerous permission, so {@code startService} throws
     * synchronously and no result can arrive. Both library entry points are
     * checked: {@code trySend()} must turn the throw into false, and
     * {@code send()} must let the SecurityException out.
     */
    private void recordPermissionRefusal() throws JSONException {
        boolean granted = TermuxChecks.hasRunCommandPermission(this);
        String problem = TermuxChecks.problem(this);
        String grant = TermuxChecks.grantCommand(this);
        JSONObject observed = new JSONObject();
        observed.put("permissionGranted", granted);
        observed.put("problem", problem == null ? JSONObject.NULL : problem);
        observed.put("grantCommand", grant);
        observed.put("resultReceived", false);
        report.put("permissionGranted", granted);
        report.put("observed", observed);

        if (granted) {
            fail("RUN_COMMAND permission is still granted; revoke it before this scenario");
            return;
        }

        addAssertion("permission_not_granted", true, "checkPermission=DENIED");
        addAssertion("problem_exact",
                expectedProblem().equals(problem),
                problem == null ? "null" : problem);
        addAssertion("grant_command_exact",
                expectedGrantCommand().equals(grant),
                grant);

        TermuxCommand command = build("printf 'DEVICE_TEST_COMMAND_RAN\\n'");
        boolean trySendReturned = command.trySend();
        observed.put("trySendReturned", trySendReturned);
        addAssertion("try_send_false", !trySendReturned,
                "trySend=" + trySendReturned);

        try {
            command.send();
            observed.put("sendThrew", false);
            addAssertion("send_threw", false,
                    "send() returned although the permission is not granted");
        } catch (SecurityException e) {
            String message = e.getMessage() == null ? "" : e.getMessage();
            observed.put("sendThrew", true);
            observed.put("securityException",
                    e.getClass().getName() + ": " + message);
            addAssertion("send_threw_security_exception", true,
                    firstLine(message));
            addAssertion("exception_names_permission",
                    message.contains(TermuxContract.PERMISSION_RUN_COMMAND),
                    firstLine(message));
        }
    }

    private String expectedProblem() {
        return "missing " + TermuxContract.PERMISSION_RUN_COMMAND
                + "; run: adb shell " + expectedGrantCommand();
    }

    private String expectedGrantCommand() {
        return "pm grant " + getPackageName() + " "
                + TermuxContract.PERMISSION_RUN_COMMAND;
    }

    private void sendWithResult(String script) throws JSONException {
        TermuxCommand command = build(script);
        timeout = () -> {
            if (!finished) {
                try {
                    addAssertion("result_received", false,
                            "Termux did not answer within " + RESULT_TIMEOUT_MS + " ms");
                } catch (JSONException ignored) {
                    // fail() still writes the reason below.
                }
                fail("no Termux result within " + RESULT_TIMEOUT_MS + " ms");
            }
        };
        handler.postDelayed(timeout, RESULT_TIMEOUT_MS);

        try {
            command.send(result -> onResult(result));
        } catch (RuntimeException e) {
            handler.removeCallbacks(timeout);
            fail("send threw: " + e.getClass().getName() + ": " + e.getMessage());
        }
    }

    private void onResult(TermuxResult result) {
        if (finished) return;
        if (timeout != null) handler.removeCallbacks(timeout);
        try {
            putResult(result);
            assertResult(result);
        } catch (JSONException e) {
            fail("JSON: " + e.getMessage());
            return;
        }
        finishReport();
    }

    private void assertResult(TermuxResult result) throws JSONException {
        switch (scenario) {
            case "exec":
                addAssertion("result_received", true, "Termux answered");
                addAssertion("err_ok", result.errCode == TermuxContract.ERR_OK,
                        "errCode=" + result.errCode);
                addAssertion("exit_zero",
                        result.exitCode != null && result.exitCode == 0,
                        "exitCode=" + result.exitCode);
                break;
            case "success":
                addAssertion("result_received", true, "Termux answered");
                addAssertion("err_ok", result.errCode == TermuxContract.ERR_OK,
                        "errCode=" + result.errCode);
                addAssertion("exit_zero",
                        result.exitCode != null && result.exitCode == 0,
                        "exitCode=" + result.exitCode);
                addAssertion("ok", result.ok(), "ok()=" + result.ok());
                addAssertion("line_exact", "device_test=ok".equals(result.line),
                        "line=" + result.line);
                addAssertion("value_exact",
                        "ok".equals(result.values.get("device_test")),
                        "device_test=" + result.values.get("device_test"));
                addAssertion("stdout_exact",
                        "RESULT device_test=ok\n".equals(result.stdout),
                        snippet(result.stdout));
                addAssertion("stderr_empty", result.stderr.isEmpty(),
                        snippet(result.stderr));
                addAssertion("errmsg_empty", result.errmsg.isEmpty(),
                        snippet(result.errmsg));
                break;
            case "allow_external_off":
                addAssertion("result_received", true, "Termux answered");
                addAssertion("err_code_exact",
                        result.errCode == ALLOW_OFF_ERR_CODE,
                        "errCode=" + result.errCode);
                addAssertion("exit_code_null", result.exitCode == null,
                        "exitCode=" + result.exitCode);
                addAssertion("stdout_empty", result.stdout.isEmpty(),
                        snippet(result.stdout));
                addAssertion("stderr_empty", result.stderr.isEmpty(),
                        snippet(result.stderr));
                addAssertion("line_null", result.line == null,
                        "line=" + result.line);
                addAssertion("ok_false", !result.ok(), "ok()=" + result.ok());
                addAssertion("errmsg_exact",
                        ALLOW_OFF_ERRMSG.equals(result.errmsg),
                        snippet(result.errmsg));
                addAssertion("summary_exact",
                        ALLOW_OFF_SUMMARY.equals(result.summary()),
                        result.summary());
                addAssertion("values_empty", result.values.isEmpty(),
                        result.values.toString());
                addAssertion("command_did_not_run",
                        !result.stdout.contains("DEVICE_TEST_COMMAND_RAN"),
                        snippet(result.stdout));
                break;
            default:
                addAssertion("result_received", false,
                        "unexpected result for scenario " + scenario);
        }
    }

    private void putResult(TermuxResult result) throws JSONException {
        JSONObject observed = report.optJSONObject("observed");
        if (observed == null) observed = new JSONObject();
        observed.put("sendThrew", false);
        observed.put("securityException", JSONObject.NULL);
        observed.put("resultReceived", true);
        observed.put("errCode", result.errCode);
        observed.put("errmsg", result.errmsg);
        observed.put("exitCode",
                result.exitCode == null ? JSONObject.NULL : result.exitCode);
        observed.put("stdout", result.stdout);
        observed.put("stderr", result.stderr);
        observed.put("line", result.line == null ? JSONObject.NULL : result.line);
        observed.put("summary", result.summary());
        observed.put("ok", result.ok());
        JSONObject values = new JSONObject();
        for (Map.Entry<String, String> entry : result.values.entrySet()) {
            values.put(entry.getKey(), entry.getValue());
        }
        observed.put("values", values);
        observed.put("atElapsedMs", SystemClock.elapsedRealtime());
        report.put("observed", observed);
    }

    private JSONObject baseReport(String scenarioName) throws JSONException {
        JSONObject document = new JSONObject();
        document.put("schema", 1);
        document.put("package", getPackageName());
        document.put("scenario", scenarioName == null ? JSONObject.NULL : scenarioName);
        document.put("startedAt", isoNow());
        document.put("termuxPackage", TermuxContract.PACKAGE);
        document.put("termuxInstalled", TermuxChecks.isTermuxInstalled(this));
        document.put("termuxVersion", TermuxChecks.termuxVersion(this));
        document.put("supportsResult", TermuxChecks.supportsResult(this));
        document.put("permissionGranted", TermuxChecks.hasRunCommandPermission(this));
        document.put("assertions", new JSONArray());
        document.put("observed", new JSONObject());
        return document;
    }

    private TermuxCommand build(String script) {
        return TermuxCommand.builder(this)
                .script(TermuxContract.DEFAULT_SH)
                .args("-c", script)
                .workdir(TermuxContract.DEFAULT_HOME)
                .background(true)
                .label("termux-adb-bridge device test")
                .description(scenario)
                .build();
    }

    private void addAssertion(String name, boolean ok, String detail)
            throws JSONException {
        JSONObject assertion = new JSONObject();
        assertion.put("name", name);
        assertion.put("ok", ok);
        assertion.put("detail", detail == null ? "" : detail);
        report.getJSONArray("assertions").put(assertion);
    }

    private void fail(String reason) {
        if (finished) return;
        try {
            if (report == null) report = baseReport(scenario);
            report.put("status", "failed");
            report.put("reason", reason == null ? "failed" : reason);
            report.put("failedAt", isoNow());
        } catch (JSONException e) {
            Log.e(TAG, "cannot record the failure", e);
        }
        finishReport();
    }

    private void finishReport() {
        if (finished) return;
        try {
            JSONArray assertions = report.optJSONArray("assertions");
            boolean allOk = assertions != null;
            if (assertions != null) {
                for (int i = 0; i < assertions.length(); i++) {
                    if (!assertions.getJSONObject(i).optBoolean("ok", false)) {
                        allOk = false;
                    }
                }
            }
            if (!report.has("status")) {
                report.put("status", allOk ? "passed" : "failed");
            }
            if (!report.has("reason")) {
                report.put("reason", allOk ? "" : "one or more assertions failed");
            }
            report.put("finishedAt", isoNow());
            writeReport();
            statusView.setText(displayText());
            Log.i(TAG, displayText().replace('\n', ' '));
        } catch (JSONException e) {
            Log.e(TAG, "cannot finish the report", e);
        }
        finished = true;
        // Deliberately no finish(): the PASS/FAIL screen is the recorded
        // evidence and the next scenario replaces it. The system back key or
        // the end of the instrumentation leaves the app normally.
    }

    /** What the recording shows: verdict, scenario, and the exact refusal. */
    private String displayText() {
        StringBuilder text = new StringBuilder();
        text.append(verdict()).append(' ').append(scenarioLabel())
                .append("\n\n");
        String reason = report.optString("reason", "");
        if (!reason.isEmpty()) text.append(reason).append("\n\n");
        JSONObject observed = report.optJSONObject("observed");
        if (observed != null) {
            String errmsg = observed.optString("errmsg", "");
            if (!errmsg.isEmpty()) text.append(errmsg).append("\n\n");
            String problem = observed.optString("problem", "");
            if (!problem.isEmpty()) text.append(problem).append("\n\n");
            String security = observed.optString("securityException", "");
            if (!security.isEmpty()) text.append(security).append("\n\n");
            String gate = observed.optString("gateSentence", "");
            if (!gate.isEmpty()) text.append(gate).append("\n\n");
            String summary = observed.optString("summary", "");
            if (!summary.isEmpty()) {
                text.append("summary: ").append(summary).append('\n');
            }
            if (observed.has("exitCode") && !observed.isNull("exitCode")) {
                text.append("exitCode=").append(observed.optInt("exitCode"))
                        .append('\n');
            }
            String stdout = observed.optString("stdout", "");
            if (!stdout.isEmpty()) text.append(firstLine(stdout)).append('\n');
        }
        return text.toString().trim();
    }

    private String verdict() {
        String status = report.optString("status", "?");
        if ("passed".equals(status)) return "PASS";
        if ("failed".equals(status)) return "FAIL";
        return status.toUpperCase(Locale.US);
    }

    private String scenarioLabel() {
        switch (scenario == null ? "" : scenario) {
            case "allow_external_off":
                return "allow-external-apps off";
            case "permission_revoked":
                return "missing RUN_COMMAND permission";
            case "version_below_supported":
                return "version below 0.109";
            case "success":
                return "success";
            case "exec":
                return "exec";
            case "permission_state":
                return "permission state";
            default:
                return String.valueOf(scenario);
        }
    }

    private void writeReport() {
        String text;
        try {
            text = report.toString(2) + "\n";
        } catch (JSONException e) {
            Log.e(TAG, "cannot render the report", e);
            return;
        }
        write(new File(getFilesDir(), RESULT_FILE), text);
        File external = getExternalFilesDir(null);
        if (external != null) {
            write(new File(external, RESULT_FILE), text);
        }
    }

    private void write(File target, String text) {
        try {
            File parent = target.getParentFile();
            if (parent != null) parent.mkdirs();
            File temporary = new File(target.getPath() + ".tmp");
            try (FileOutputStream out = new FileOutputStream(temporary)) {
                out.write(text.getBytes(StandardCharsets.UTF_8));
                out.getFD().sync();
            }
            if (target.exists()) target.delete();
            if (!temporary.renameTo(target)) {
                try (FileOutputStream out = new FileOutputStream(target)) {
                    out.write(text.getBytes(StandardCharsets.UTF_8));
                }
                temporary.delete();
            }
        } catch (IOException e) {
            Log.e(TAG, "cannot write " + target, e);
        }
    }

    private static String decode(String encoded) {
        if (encoded == null || encoded.isEmpty()) return null;
        try {
            byte[] bytes = Base64.decode(encoded, Base64.DEFAULT);
            String text = new String(bytes, StandardCharsets.UTF_8);
            return text.isEmpty() ? null : text;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    private static String snippet(String value) {
        if (value == null) return "null";
        String text = value.replace("\r\n", "\n").replace('\r', '\n');
        return text.length() <= 300 ? text : text.substring(0, 300) + "...";
    }

    private static String firstLine(String value) {
        if (value == null) return "";
        String text = value.replace("\r\n", "\n").replace('\r', '\n');
        int newline = text.indexOf('\n');
        String line = newline < 0 ? text : text.substring(0, newline);
        return line.length() <= 300 ? line : line.substring(0, 300) + "...";
    }

    private static String isoNow() {
        SimpleDateFormat format =
                new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US);
        format.setTimeZone(TimeZone.getTimeZone("UTC"));
        return format.format(new Date());
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
