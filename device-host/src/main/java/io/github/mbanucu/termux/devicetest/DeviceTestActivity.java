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
 * <p>It is launched by adb with a scenario name and writes one JSON document
 * that {@code tests/device.sh} reads. The app is deliberately not part of the
 * published libraries: it consumes {@code io.github.mbanucu:termux-run-command}
 * from Maven Central so the proof goes through the released API.
 *
 * <p>The three assertions are made by Termux itself:
 * <ul>
 *   <li>{@code success}: the command runs and Termux returns its result;</li>
 *   <li>{@code allow_external_off}: Termux refuses before the shell starts and
 *       names {@code allow-external-apps} in the result bundle;</li>
 *   <li>{@code permission_revoked}: Android refuses the service start with a
 *       {@link SecurityException} before Termux sees the intent.</li>
 * </ul>
 *
 * <p>{@code version_below_supported} is always an explicit skip. The installed
 * Termux is 0.118.3; producing the below-0.109 no-result branch would mean
 * replacing the phone's Termux, which this run does not do.
 */
public final class DeviceTestActivity extends Activity {

    private static final String TAG = "DeviceTestActivity";
    private static final String EXTRA_SCENARIO = "scenario";
    private static final String EXTRA_SCRIPT_B64 = "script_b64";
    private static final String RESULT_FILE = "device-result.json";
    private static final long RESULT_TIMEOUT_MS = 20_000L;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private TextView statusView;
    private boolean finished;
    private String scenario;
    private JSONObject report;
    private Runnable timeout;
    private Runnable finishRunnable;
    private boolean sendThrew;
    private String securityException;
    private boolean resultReceived;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        statusView = new TextView(this);
        statusView.setBackgroundColor(Color.WHITE);
        statusView.setTextColor(Color.BLACK);
        statusView.setTextSize(16);
        statusView.setPadding(dp(24), dp(48), dp(24), dp(24));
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
        finishRunnable = null;
        finished = false;
        sendThrew = false;
        securityException = null;
        resultReceived = false;
        scenario = intent == null ? null : intent.getStringExtra(EXTRA_SCENARIO);

        try {
            report = baseReport(scenario);
        } catch (JSONException e) {
            Log.e(TAG, "cannot build the report", e);
            finish();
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
                    sendWithResult(script, false);
                    break;
                }
                case "success": {
                    if (!hasPermission()) return;
                    sendWithResult("printf 'RESULT device_test=ok\\n'", false);
                    break;
                }
                case "allow_external_off": {
                    if (!hasPermission()) return;
                    sendWithResult("printf 'DEVICE_TEST_COMMAND_RAN\\n'", false);
                    break;
                }
                case "permission_revoked": {
                    boolean granted = TermuxChecks.hasRunCommandPermission(this);
                    report.put("permissionGranted", granted);
                    if (granted) {
                        fail("RUN_COMMAND permission is still granted; revoke it before this scenario");
                        return;
                    }
                    sendWithResult("printf 'DEVICE_TEST_COMMAND_RAN\\n'", true);
                    break;
                }
                case "permission_state": {
                    boolean granted = TermuxChecks.hasRunCommandPermission(this);
                    report.put("permissionGranted", granted);
                    addAssertion("permission_reported", true, "granted=" + granted);
                    finishReport();
                    break;
                }
                case "version_below_supported": {
                    recordVersionGate();
                    break;
                }
                default:
                    fail("unknown scenario: " + scenario);
            }
        } catch (JSONException e) {
            fail("JSON: " + e.getMessage());
        } catch (RuntimeException e) {
            fail(e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    /** Records the installed version and the reason the old-Termux branch is skipped. */
    private void recordVersionGate() throws JSONException {
        boolean installed = TermuxChecks.isTermuxInstalled(this);
        String version = TermuxChecks.termuxVersion(this);
        int minor = TermuxContract.minorOf(version);
        boolean supports = TermuxChecks.supportsResult(this);

        JSONObject observed = new JSONObject();
        observed.put("installed", installed);
        observed.put("termuxVersion", version);
        observed.put("minor", minor);
        observed.put("supportsResult", supports);
        report.put("observed", observed);

        if (!installed) {
            fail("Termux is not installed");
            return;
        }

        addAssertion("termux_installed", true, version);
        addAssertion("version_observed", true,
                "minor=" + minor + " supportsResult=" + supports);
        report.put("status", "skipped");
        if (minor < 0) {
            report.put("reason",
                    "the installed Termux version is unreadable; the below-0.109 "
                            + "no-result branch cannot be produced without replacing the install");
        } else if (minor >= TermuxContract.RESULT_MINOR_VERSION) {
            report.put("reason",
                    "installed Termux " + version + " is >= 0.109; producing the "
                            + "below-0.109 no-result branch would replace the phone's Termux, "
                            + "so this run records an explicit skip");
        } else {
            report.put("reason",
                    "installed Termux " + version + " is below 0.109; this run records "
                            + "the version gate but does not assert the no-result branch");
        }
        finishReport();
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

    private void sendWithResult(String script, boolean expectSecurityException)
            throws JSONException {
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
            if (expectSecurityException) {
                handler.removeCallbacks(timeout);
                try {
                    addAssertion("start_service_threw", false,
                            "startService returned although the permission is not granted");
                } catch (JSONException ignored) {
                    // fail() still writes the reason below.
                }
                fail("expected a SecurityException for the missing RUN_COMMAND permission");
            }
        } catch (RuntimeException e) {
            handler.removeCallbacks(timeout);
            sendThrew = true;
            securityException = e.getClass().getName() + ": " + e.getMessage();
            putException(e);
            if (expectSecurityException) {
                assertPermissionRefusal(e);
                finishReport();
            } else {
                fail("send threw: " + securityException);
            }
        }
    }

    private void onResult(TermuxResult result) {
        if (finished) return;
        if (timeout != null) handler.removeCallbacks(timeout);
        resultReceived = true;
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
                addAssertion("exit_zero", result.exitCode != null && result.exitCode == 0,
                        "exitCode=" + result.exitCode);
                break;
            case "success":
                addAssertion("result_received", true, "Termux answered");
                addAssertion("err_ok", result.errCode == TermuxContract.ERR_OK,
                        "errCode=" + result.errCode);
                addAssertion("exit_zero", result.exitCode != null && result.exitCode == 0,
                        "exitCode=" + result.exitCode);
                addAssertion("result_line",
                        "ok".equals(result.values.get("device_test")),
                        "device_test=" + result.values.get("device_test"));
                break;
            case "allow_external_off": {
                String errmsg = result.errmsg == null ? "" : result.errmsg;
                String stdout = result.stdout == null ? "" : result.stdout;
                addAssertion("result_received", true, "Termux answered");
                addAssertion("termux_refused", result.errCode != TermuxContract.ERR_OK,
                        "errCode=" + result.errCode);
                addAssertion("allow_external_apps_named",
                        errmsg.contains(TermuxContract.ALLOW_EXTERNAL_APPS_KEY),
                        errmsg);
                addAssertion("no_exit_code", result.exitCode == null,
                        "exitCode=" + result.exitCode);
                addAssertion("command_did_not_run",
                        !stdout.contains("DEVICE_TEST_COMMAND_RAN"),
                        "stdout=" + firstLine(stdout));
                break;
            }
            default:
                addAssertion("result_received", false,
                        "unexpected result for scenario " + scenario);
        }
    }

    private void assertPermissionRefusal(RuntimeException exception) {
        boolean security = exception instanceof SecurityException;
        String message = exception.getMessage() == null ? "" : exception.getMessage();
        try {
            addAssertion("permission_not_granted",
                    !TermuxChecks.hasRunCommandPermission(this),
                    "checkPermission=" + TermuxChecks.hasRunCommandPermission(this));
            addAssertion("start_service_threw", sendThrew, securityException);
            addAssertion("security_exception", security,
                    exception.getClass().getName());
            addAssertion("refusal_names_permission",
                    message.contains(TermuxContract.PERMISSION_RUN_COMMAND)
                            || message.contains("Permission Denial"),
                    firstLine(message));
        } catch (JSONException e) {
            Log.e(TAG, "cannot record permission assertions", e);
        }
    }

    private void putResult(TermuxResult result) throws JSONException {
        JSONObject observed = report.optJSONObject("observed");
        if (observed == null) observed = new JSONObject();
        observed.put("sendThrew", sendThrew);
        observed.put("securityException",
                securityException == null ? JSONObject.NULL : securityException);
        observed.put("resultReceived", true);
        observed.put("errCode", result.errCode);
        observed.put("errmsg", result.errmsg);
        observed.put("exitCode",
                result.exitCode == null ? JSONObject.NULL : result.exitCode);
        observed.put("stdout", result.stdout);
        observed.put("stderr", result.stderr);
        observed.put("line", result.line == null ? JSONObject.NULL : result.line);
        JSONObject values = new JSONObject();
        for (Map.Entry<String, String> entry : result.values.entrySet()) {
            values.put(entry.getKey(), entry.getValue());
        }
        observed.put("values", values);
        observed.put("atElapsedMs", SystemClock.elapsedRealtime());
        report.put("observed", observed);
    }

    private void putException(RuntimeException exception) {
        try {
            JSONObject observed = report.optJSONObject("observed");
            if (observed == null) observed = new JSONObject();
            observed.put("sendThrew", true);
            observed.put("securityException", securityException);
            observed.put("resultReceived", false);
            observed.put("permissionGranted",
                    TermuxChecks.hasRunCommandPermission(this));
            observed.put("exception", exception.getClass().getName());
            report.put("observed", observed);
        } catch (JSONException e) {
            Log.e(TAG, "cannot record the send exception", e);
        }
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
        } catch (JSONException e) {
            Log.e(TAG, "cannot finish the report", e);
        }
        finished = true;
        finishRunnable = this::finish;
        handler.postDelayed(finishRunnable, 2_000L);
    }

    /** What the recording shows: status, scenario, and the exact refusal text. */
    private String displayText() {
        StringBuilder text = new StringBuilder();
        text.append(report.optString("status", "?").toUpperCase(Locale.US))
                .append("\n\n")
                .append(scenario)
                .append("\n\n");
        String reason = report.optString("reason", "");
        if (!reason.isEmpty()) text.append(reason).append("\n\n");
        JSONObject observed = report.optJSONObject("observed");
        if (observed != null) {
            String errmsg = observed.optString("errmsg", "");
            if (!errmsg.isEmpty()) text.append(errmsg).append("\n\n");
            String security = observed.optString("securityException", "");
            if (!security.isEmpty()) text.append(security).append("\n\n");
            if (observed.has("exitCode") && !observed.isNull("exitCode")) {
                text.append("exitCode=").append(observed.optInt("exitCode")).append('\n');
            }
            String stdout = observed.optString("stdout", "");
            if (!stdout.isEmpty()) text.append(firstLine(stdout)).append('\n');
        }
        return text.toString();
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
