package org.chipdesign.sensorstream;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Process;
import android.os.SystemClock;
import android.util.Base64;
import java.io.PrintStream;
import java.io.BufferedOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Timer;
import java.util.TimerTask;
import javax.net.ssl.SSLSocket;
import org.json.JSONObject;
import org.chipdesign.sensor.SensorStream;

/** Foreground means a visible ongoing notification, not a foreground page. */
public final class SensorService extends Service implements SensorEventListener {
    private volatile SSLSocket socket;
    private volatile PrintStream output;
    private volatile long lastWrite;
    private volatile boolean stopped;
    private SensorManager sensors;
    private HandlerThread callbacks;
    private Timer watchdog;
    private final SensorOutbox outbox=new SensorOutbox();

    public IBinder onBind(Intent intent) { return null; }

    public int onStartCommand(Intent intent,int flags,int id) {
        if (intent==null || "STOP".equals(intent.getAction())) { stopSelf();return START_NOT_STICKY; }
        if (callbacks!=null) return START_NOT_STICKY;
        NotificationManager notifications=getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(new NotificationChannel("sensor", "六轴采集", NotificationManager.IMPORTANCE_LOW));
        Intent stop=new Intent(this,SensorService.class).setAction("STOP");
        PendingIntent action=PendingIntent.getService(this,0,stop,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        startForeground(1,new Notification.Builder(this,"sensor")
            .setSmallIcon(android.R.drawable.ic_menu_compass).setContentTitle("正在只读采集六轴传感器")
            .setContentText("加密发送到电脑 · 点击停止 · 最长30分钟").setOngoing(true)
            .setContentIntent(action).addAction(new Notification.Action.Builder(null,"停止",action).build()).build());
        stopped=false;lastWrite=System.nanoTime();
        final long start=lastWrite;
        watchdog=new Timer(true);watchdog.scheduleAtFixedRate(new TimerTask() {
            public void run() {
                if (System.nanoTime()-lastWrite>15000000000L || System.nanoTime()-start>1800000000000L) stopSelf();
            }
        },1000,1000);
        callbacks=new HandlerThread("six-axis-only");callbacks.start();
        final String config=intent.getStringExtra("config");
        new Thread(() -> {
            try {
                JSONObject c=new JSONObject(new String(Base64.decode(config,Base64.DEFAULT),StandardCharsets.UTF_8));
                socket=SensorStream.openWifiSocket(new String[]{"--wifi-listen",c.getString("phone"),
                    c.getString("port"),c.getString("host"),c.getString("keys"),c.getString("token")});
                if(stopped) {socket.close();return;}
                output=new PrintStream(new BufferedOutputStream(socket.getOutputStream(),4096),false,"UTF-8");
                output.println("{\"kind\":\"hello\",\"token\":\""+c.getString("token")+"\"}");
                output.println("{\"kind\":\"ready\",\"pid\":"+Process.myPid()+",\"period_us\":20000,\"source_sha256\":\""+BuildInfo.SOURCE_SHA256+"\"}");sent();
                synchronized(this) {
                    if(stopped)return;
                    sensors=getSystemService(SensorManager.class);
                    Sensor accel=sensors.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
                    Sensor gyro=sensors.getDefaultSensor(Sensor.TYPE_GYROSCOPE);
                    if(accel==null || gyro==null) throw new IllegalStateException("Missing physical sensors");
                    Handler handler=new Handler(callbacks.getLooper());
                    if(!sensors.registerListener(this,accel,20000,handler) || !sensors.registerListener(this,gyro,20000,handler))
                        throw new IllegalStateException("Subscription failed");
                }
                long heartbeatAt=System.nanoTime();
                while(!stopped) {
                    if(outbox.overflowed()) {
                        output.println("{\"kind\":\"error\",\"message\":\"手机发送队列溢出，采集已停止；未补造丢失数据\"}");
                        sent();stopSelf();return;
                    }
                    SensorOutbox.Sample sample=outbox.poll(500);
                    if(sample!=null){output.println(sample.line());sent();}
                    if(System.nanoTime()-heartbeatAt>=1000000000L) {
                        output.println("{\"kind\":\"heartbeat\",\"queue_peak\":"+outbox.peak()+
                            ",\"accel_count\":"+outbox.accelCount()+",\"gyro_count\":"+outbox.gyroCount()+"}");
                        sent();heartbeatAt=System.nanoTime();
                    }
                }
            } catch(Exception error) {stopSelf();}
        },"sensor-tls").start();
        return START_NOT_STICKY;
    }

    private void sent() {
        PrintStream out=output;
        if(out!=null){out.flush();if(out.checkError())stopSelf();else lastWrite=System.nanoTime();}
    }

    public void onSensorChanged(SensorEvent event) {
        int type=event.sensor.getType();
        if(!stopped && (type==1 || type==4) && event.values.length>=3)
            outbox.offer(type,event.timestamp,SystemClock.elapsedRealtimeNanos(),event.values);
    }
    public void onAccuracyChanged(Sensor sensor,int accuracy) { }

    public synchronized void onDestroy() {
        stopped=true;
        if(socket!=null)try{socket.close();}catch(Exception ignored){}
        if(watchdog!=null)watchdog.cancel();
        if(sensors!=null)sensors.unregisterListener(this);
        if(callbacks!=null)callbacks.quitSafely();
        stopForeground(true);super.onDestroy();
    }
}
