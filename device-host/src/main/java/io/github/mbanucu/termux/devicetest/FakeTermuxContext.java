package io.github.mbanucu.termux.devicetest;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.test.mock.MockContext;
import android.test.mock.MockPackageManager;

import io.github.mbanucu.termux.TermuxContract;

/**
 * A test-only Termux install with a chosen version name.
 *
 * <p>The below-0.109 no-result branch cannot be produced on a phone without
 * replacing the installed Termux, which this suite must not do. The library
 * reads the version through {@link PackageManager#getPackageInfo(String, int)},
 * so the branch is exercised at exactly that boundary: a context whose
 * PackageManager reports {@code com.termux} at 0.108.0. No package is installed
 * or changed, and the real Termux is untouched.
 *
 * <p>{@code android.test.mock} is an optional platform library, compiled
 * against the SDK's {@code optional/android.test.mock.jar} and named in the
 * app manifest's {@code <uses-library>} so the device class loader can find
 * it. This class is app code, not library code.
 */
final class FakeTermuxContext extends MockContext {

    private final String versionName;

    FakeTermuxContext(String versionName) {
        this.versionName = versionName;
    }

    @Override
    public String getPackageName() {
        return "io.github.mbanucu.termux.devicetest";
    }

    @Override
    public Context getApplicationContext() {
        return this;
    }

    @Override
    public PackageManager getPackageManager() {
        return new MockPackageManager() {
            @Override
            public PackageInfo getPackageInfo(String packageName, int flags)
                    throws PackageManager.NameNotFoundException {
                if (!TermuxContract.PACKAGE.equals(packageName)) {
                    throw new PackageManager.NameNotFoundException(packageName);
                }
                PackageInfo info = new PackageInfo();
                info.packageName = packageName;
                info.versionName = versionName;
                return info;
            }

            @Override
            public int checkPermission(String permName, String pkgName) {
                return PackageManager.PERMISSION_GRANTED;
            }
        };
    }
}
