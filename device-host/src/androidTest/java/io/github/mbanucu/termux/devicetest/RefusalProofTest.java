package io.github.mbanucu.termux.devicetest;

import android.content.Context;
import android.content.Intent;
import android.os.SystemClock;

import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;

import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

import io.github.mbanucu.termux.TermuxContract;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

/**
 * Instrumented assertions for the three refusals and the success control.
 *
 * <p>{@code tests/device.sh} sets the Termux property or the RUN_COMMAND
 * permission around each method and invokes them one at a time:
 *
 * <pre>
 * -e class io.github.mbanucu.termux.devicetest.RefusalProofTest#allowExternalAppsOff
 * </pre>
 *
 * <p>The activity writes the library's parsed result to
 * {@code files/device-result.json}; these tests assert the exact fields, not
 * merely that the command failed. They also append a PASS line to
 * {@code files/proof.log}, which the host reads as evidence.
 */
@RunWith(AndroidJUnit4.class)
public class RefusalProofTest {

    private static final String RESULT_FILE = "device-result.json";
    private static final String PROOF_LOG = "proof.log";
    private static final long TIMEOUT_MS = 30_000L;

    @Test
    public void allowExternalAppsOff() throws Exception {
        JSONObject report = runScenario("allow_external_off");
        JSONObject observed = report.getJSONObject("observed");

        assertEquals(DeviceTestActivity.ALLOW_OFF_ERR_CODE,
                observed.getInt("errCode"));
        assertTrue("Termux must not report an exit code for the refusal",
                observed.isNull("exitCode"));
        assertEquals("", observed.getString("stdout"));
        assertEquals("", observed.getString("stderr"));
        assertTrue("stdout must not carry a RESULT line", observed.isNull("line"));
        assertFalse(observed.getBoolean("ok"));
        assertEquals(DeviceTestActivity.ALLOW_OFF_ERRMSG,
                observed.getString("errmsg"));
        assertEquals(DeviceTestActivity.ALLOW_OFF_SUMMARY,
                observed.getString("summary"));
        assertEquals(0, observed.getJSONObject("values").length());
        assertFalse(observed.getString("stdout").contains("DEVICE_TEST_COMMAND_RAN"));

        pass("PASS allow-external-apps off: errCode="
                + DeviceTestActivity.ALLOW_OFF_ERR_CODE
                + ", exitCode=null, errmsg=<exact 0.118.3 text>, summary="
                + DeviceTestActivity.ALLOW_OFF_SUMMARY);
    }

    @Test
    public void controlSuccess() throws Exception {
        JSONObject report = runScenario("success");
        JSONObject observed = report.getJSONObject("observed");

        assertEquals(TermuxContract.ERR_OK, observed.getInt("errCode"));
        assertEquals(0, observed.getInt("exitCode"));
        assertTrue(observed.getBoolean("ok"));
        assertEquals("device_test=ok", observed.getString("line"));
        assertEquals("ok",
                observed.getJSONObject("values").getString("device_test"));
        assertEquals("RESULT device_test=ok\n", observed.getString("stdout"));
        assertEquals("", observed.getString("stderr"));
        assertEquals("", observed.getString("errmsg"));

        pass("PASS success: errCode=-1, exitCode=0, line=device_test=ok");
    }

    @Test
    public void missingRunCommandPermission() throws Exception {
        JSONObject report = runScenario("permission_revoked");
        JSONObject observed = report.getJSONObject("observed");
        Context context = InstrumentationRegistry.getInstrumentation()
                .getTargetContext();

        assertFalse(report.getBoolean("permissionGranted"));
        String grant = "pm grant " + context.getPackageName() + " "
                + TermuxContract.PERMISSION_RUN_COMMAND;
        assertEquals("missing " + TermuxContract.PERMISSION_RUN_COMMAND
                + "; run: adb shell " + grant, observed.getString("problem"));
        assertEquals(grant, observed.getString("grantCommand"));
        assertFalse(observed.getBoolean("trySendReturned"));
        assertTrue(observed.getBoolean("sendThrew"));
        assertFalse(observed.getBoolean("resultReceived"));

        String exception = observed.getString("securityException");
        assertTrue(exception.startsWith("java.lang.SecurityException:"));
        assertTrue(exception.contains(TermuxContract.PERMISSION_RUN_COMMAND));

        pass("PASS missing RUN_COMMAND permission: problem=<exact>, "
                + "trySend=false, send=SecurityException("
                + TermuxContract.PERMISSION_RUN_COMMAND + ")");
    }

    @Test
    public void versionBelowSupported() throws Exception {
        JSONObject report = runScenario("version_below_supported");
        JSONObject observed = report.getJSONObject("observed");

        assertTrue(observed.getBoolean("installed"));
        assertTrue(observed.getBoolean("fakeInstalled"));
        assertEquals(DeviceTestActivity.FAKE_OLD_VERSION,
                observed.getString("fakeVersion"));
        assertEquals(108, observed.getInt("fakeMinor"));
        assertFalse(observed.getBoolean("fakeSupportsResult"));
        assertTrue(observed.getBoolean("realSupportsResult"));
        assertTrue(observed.getBoolean("boundarySupportsResult"));
        assertEquals(DeviceTestActivity.VERSION_GATE_SENTENCE,
                observed.getString("gateSentence"));

        pass("PASS version gate: fake=" + DeviceTestActivity.FAKE_OLD_VERSION
                + " supportsResult=false; "
                + DeviceTestActivity.RESULT_FLOOR_VERSION + " supportsResult=true");
    }

    private JSONObject runScenario(String scenario) throws Exception {
        Context context = InstrumentationRegistry.getInstrumentation()
                .getTargetContext();
        context.deleteFile(RESULT_FILE);

        Intent intent = new Intent(context, DeviceTestActivity.class)
                .putExtra("scenario", scenario)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                        | Intent.FLAG_ACTIVITY_CLEAR_TOP
                        | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        InstrumentationRegistry.getInstrumentation().startActivitySync(intent);

        JSONObject report = waitForReport(context, scenario);
        assertEquals("scenario status", "passed", report.getString("status"));
        return report;
    }

    private JSONObject waitForReport(Context context, String scenario)
            throws Exception {
        long deadline = SystemClock.uptimeMillis() + TIMEOUT_MS;
        String last = "no report";
        while (SystemClock.uptimeMillis() < deadline) {
            File file = new File(context.getFilesDir(), RESULT_FILE);
            if (file.isFile()) {
                try {
                    String text = read(file);
                    JSONObject report = new JSONObject(text);
                    if (scenario.equals(report.optString("scenario"))
                            && !report.optString("finishedAt").isEmpty()) {
                        return report;
                    }
                    last = "stale report: " + report.optString("scenario");
                } catch (Exception failed) {
                    last = failed.getClass().getSimpleName() + ": "
                            + failed.getMessage();
                }
            }
            Thread.sleep(100L);
        }
        fail("the proof activity did not write " + scenario + " within "
                + TIMEOUT_MS + " ms: " + last);
        return new JSONObject();
    }

    private static String read(File file) throws IOException {
        try (FileInputStream in = new FileInputStream(file)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[4096];
            int count;
            while ((count = in.read(buffer)) != -1) {
                out.write(buffer, 0, count);
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private void pass(String line) throws IOException {
        Context context = InstrumentationRegistry.getInstrumentation()
                .getTargetContext();
        File log = new File(context.getFilesDir(), PROOF_LOG);
        try (FileOutputStream out = new FileOutputStream(log, true)) {
            out.write((line + "\n").getBytes(StandardCharsets.UTF_8));
            out.getFD().sync();
        }
        System.out.println(line);
    }
}
