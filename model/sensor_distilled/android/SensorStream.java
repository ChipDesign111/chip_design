package org.chipdesign.sensor;

import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Locale;
import java.util.Timer;
import java.util.TimerTask;
import java.io.PrintStream;
import java.net.InetAddress;
import java.security.KeyStore;
import java.security.MessageDigest;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLServerSocket;
import java.util.Base64;
import java.io.ByteArrayInputStream;

/** Temporary shell process: only accelerometer and gyroscope subscriptions.
 * No Activity, APK installation or settings changes. Optional pinned TLS output.
 * Android classes are reflected so building needs javac and D8, not android.jar.
 */
public final class SensorStream {
    private static volatile long lastWrite = System.nanoTime();
    private static void sent() {
        System.out.flush();
        if (System.out.checkError()) System.exit(0);
        lastWrite = System.nanoTime();
    }

    public static SSLSocket openWifiSocket(String[] args) throws Exception {
        if (args.length != 6 || !args[5].matches("[0-9a-f]{64}"))
            throw new IllegalArgumentException("Invalid Wi-Fi listener parameters");
        KeyStore store = KeyStore.getInstance("PKCS12");
        store.load(new ByteArrayInputStream(Base64.getDecoder().decode(args[4])), args[5].toCharArray());
        KeyManagerFactory keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        keys.init(store, args[5].toCharArray());
        SSLContext tls = SSLContext.getInstance("TLSv1.2");
        tls.init(keys.getKeyManagers(), null, null);
        SSLServerSocket server = (SSLServerSocket)tls.getServerSocketFactory()
            .createServerSocket(Integer.parseInt(args[2]), 2, InetAddress.getByName(args[1]));
        server.setSoTimeout(10000);
        final SSLSocket socket = (SSLSocket)server.accept();
        server.close();
        if (!socket.getInetAddress().getHostAddress().equals(args[3])) {
            socket.close();throw new SecurityException("Unexpected computer address");
        }
        socket.setSoTimeout(5000);socket.setTcpNoDelay(true);socket.startHandshake();
        byte[] auth = new byte[65];
        for (int i=0; i<auth.length; i++) {
            int value = socket.getInputStream().read();
            if (value < 0) throw new SecurityException("Missing authentication token");
            auth[i] = (byte)value;
        }
        if (!MessageDigest.isEqual(auth,(args[5]+"\n").getBytes("UTF-8"))) {
            socket.close();throw new SecurityException("Authentication failed");
        }
        return socket;
    }

    private static void wifiListen(String[] args) throws Exception {
        SSLSocket socket=openWifiSocket(args);
        System.setOut(new PrintStream(socket.getOutputStream(), true, "UTF-8"));
        System.out.println("{\"kind\":\"hello\",\"token\":\""+args[5]+"\"}");
        sent();
    }

    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        // Cleanup also runs if network initialization fails, before subscription.
        Runtime.getRuntime().addShutdownHook(new Thread(new Runnable() {
            public void run() {
                String path = System.getenv("CLASSPATH");
                if (path != null && path.matches("/data/local/tmp/chipdesign_sensor_[0-9a-f]{12}\\.zip"))
                    new java.io.File(path).delete();
            }
        }));
        final long start = System.nanoTime();
        // Independent of the output timer: a blocked socket must not keep the
        // sensor listener alive indefinitely after the computer disconnects.
        new Timer(true).scheduleAtFixedRate(new TimerTask() {
            public void run() {
                long now = System.nanoTime();
                if (now-lastWrite > 15000000000L || now-start > 1800000000000L) System.exit(0);
            }
        }, 1000, 1000);
        if (args.length > 0) {
            if (!args[0].equals("--wifi-listen")) throw new IllegalArgumentException("Unknown mode");
            wifiListen(args);
        }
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
                            sent();
                        }
                    }
                    return null;
                }
            });
        final Method unregister = managerClass.getMethod("unregisterListener", listenerClass);
        Runtime.getRuntime().addShutdownHook(new Thread(new Runnable() {
            public void run() {
                try { unregister.invoke(manager, listener); } catch (Exception ignored) { }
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
        sent();
        // A heartbeat detects a closed USB pipe even when the phone suspends sensors.
        new Timer(true).scheduleAtFixedRate(new TimerTask() {
            public void run() {
                System.out.println("{\"kind\":\"heartbeat\"}");
                sent();
            }
        }, 1000, 1000);
        looperClass.getMethod("loop").invoke(null);
    }
}
