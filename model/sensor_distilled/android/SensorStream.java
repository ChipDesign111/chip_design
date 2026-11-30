package org.chipdesign.sensor;

import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Locale;
import java.util.Timer;
import java.util.TimerTask;

/** Temporary shell process: only accelerometer and gyroscope subscriptions.
 * No Activity, APK installation, network, storage API or settings changes.
 * Android classes are reflected so building needs javac and D8, not android.jar.
 */
public final class SensorStream {
    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        final Class<?> looperClass = Class.forName("android.os.Looper");
        if (looperClass.getMethod("myLooper").invoke(null) == null) {
            looperClass.getMethod("prepareMainLooper").invoke(null);
        }
        Class<?> threadClass = Class.forName("android.app.ActivityThread");
        Object thread = threadClass.getMethod("systemMain").invoke(null);
        Class<?> contextClass = Class.forName("android.content.Context");
        Object systemContext = threadClass.getMethod("getSystemContext").invoke(thread);
        Object context = contextClass.getMethod("createPackageContext", String.class, int.class)
            .invoke(systemContext, "com.android.shell", 0);
        final Object manager = contextClass.getMethod("getSystemService", String.class)
            .invoke(context, "sensor");
        final Class<?> managerClass = Class.forName("android.hardware.SensorManager");
        final Class<?> sensorClass = Class.forName("android.hardware.Sensor");
        final Class<?> listenerClass = Class.forName("android.hardware.SensorEventListener");
        Class<?> eventClass = Class.forName("android.hardware.SensorEvent");
        final Field sensorField = eventClass.getField("sensor");
        final Field valuesField = eventClass.getField("values");
        final Field timeField = eventClass.getField("timestamp");
        final Method getType = sensorClass.getMethod("getType");
        Method getSensor = managerClass.getMethod("getDefaultSensor", int.class);
        Object accel = getSensor.invoke(manager, 1);
        Object gyro = getSensor.invoke(manager, 4);
        if (accel == null || gyro == null) {
            throw new IllegalStateException("Both accelerometer and gyroscope are required");
        }
        final Object listener = Proxy.newProxyInstance(listenerClass.getClassLoader(),
            new Class<?>[] {listenerClass}, new InvocationHandler() {
                public Object invoke(Object proxy, Method method, Object[] values) throws Exception {
                    String name = method.getName();
                    if (name.equals("hashCode")) return System.identityHashCode(proxy);
                    if (name.equals("equals")) return proxy == values[0];
                    if (name.equals("toString")) return "ChipDesignSensorReader";
                    if (name.equals("onSensorChanged")) {
                        Object event = values[0];
                        int type = (Integer)getType.invoke(sensorField.get(event));
                        float[] axes = (float[])valuesField.get(event);
                        long timestamp = timeField.getLong(event);
                        if ((type == 1 || type == 4) && axes.length >= 3) {
                            System.out.printf(Locale.US,
                                "{\"kind\":\"sensor\",\"type\":%d,\"time_ns\":%d,\"values\":[%.9g,%.9g,%.9g]}%n",
                                type, timestamp, axes[0], axes[1], axes[2]);
                            System.out.flush();
                            if (System.out.checkError()) System.exit(0);
                        }
                    }
                    return null;
                }
            });
        final Method unregister = managerClass.getMethod("unregisterListener", listenerClass);
        Runtime.getRuntime().addShutdownHook(new Thread(new Runnable() {
            public void run() {
                try { unregister.invoke(manager, listener); } catch (Exception ignored) { }
                String path = System.getenv("CLASSPATH");
                if (path != null && path.startsWith("/data/local/tmp/chipdesign_sensor_")
                    && path.endsWith(".zip")) new java.io.File(path).delete();
            }
        }));
        Method register = managerClass.getMethod("registerListener", listenerClass, sensorClass, int.class);
        if (!(Boolean)register.invoke(manager, listener, accel, 20000)
            || !(Boolean)register.invoke(manager, listener, gyro, 20000)) {
            unregister.invoke(manager, listener);
            throw new IllegalStateException("Sensor subscription was denied");
        }
        int pid = (Integer)Class.forName("android.os.Process").getMethod("myPid").invoke(null);
        System.out.println("{\"kind\":\"ready\",\"pid\":" + pid + ",\"period_us\":20000}");
        System.out.flush();
        // A heartbeat detects a closed USB pipe even when the phone suspends sensors.
        final long start = System.nanoTime();
        new Timer(true).scheduleAtFixedRate(new TimerTask() {
            public void run() {
                System.out.println("{\"kind\":\"heartbeat\"}");
                System.out.flush();
                if (System.out.checkError() || System.nanoTime()-start > 1800000000000L)
                    System.exit(0);
            }
        }, 1000, 1000);
        looperClass.getMethod("loop").invoke(null);
    }
}
