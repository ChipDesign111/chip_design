package org.chipdesign.sensor;

import java.lang.reflect.*;
import java.util.*;

/** 45s read-only timing comparison. Never accesses SensorEvent.values. */
public final class SensorTiming {
    private static final class Stats {
        int count,gaps;long previous,previousCallback,maxGap,maxLag;
        final String name;final int type;final boolean wake;
        Stats(String name,int type,boolean wake){this.name=name;this.type=type;this.wake=wake;}
        String json(){return String.format(Locale.US,
            "{\"name\":\"%s\",\"type\":%d,\"wake\":%s,\"events\":%d,\"gaps_over_60ms\":%d,\"max_gap_ms\":%.3f,\"max_callback_lag_ms\":%.3f}",
            name.replace("\\","\\\\").replace("\"","\\\""),type,wake,count,gaps,maxGap/1e6,maxLag/1e6);}
    }
    public static void main(String[] args)throws Exception {
        Locale.setDefault(Locale.US);
        Class<?> looper=Class.forName("android.os.Looper");looper.getMethod("prepareMainLooper").invoke(null);
        Class<?> activity=Class.forName("android.app.ActivityThread"),contextType=Class.forName("android.content.Context");
        Object thread=activity.getMethod("systemMain").invoke(null);
        Object system=activity.getMethod("getSystemContext").invoke(thread);
        Object context=contextType.getMethod("createPackageContext",String.class,int.class).invoke(system,"com.android.shell",0);
        final Object manager=contextType.getMethod("getSystemService",String.class).invoke(context,"sensor");
        final Class<?> managerType=Class.forName("android.hardware.SensorManager"),sensorType=Class.forName("android.hardware.Sensor");
        final Class<?> listenerType=Class.forName("android.hardware.SensorEventListener"),eventType=Class.forName("android.hardware.SensorEvent");
        final Field sensorField=eventType.getField("sensor"),timeField=eventType.getField("timestamp");
        final Method now=Class.forName("android.os.SystemClock").getMethod("elapsedRealtimeNanos");
        final Map<Object,Stats> stats=new LinkedHashMap<>();
        for(Object sensor:(List<?>)managerType.getMethod("getSensorList",int.class).invoke(manager,-1)) {
            int type=(Integer)sensorType.getMethod("getType").invoke(sensor);
            if(type!=1 && type!=4 && type!=35)continue;
            Stats s=new Stats((String)sensorType.getMethod("getName").invoke(sensor),type,
                (Boolean)sensorType.getMethod("isWakeUpSensor").invoke(sensor));stats.put(sensor,s);
        }
        final Object listener=Proxy.newProxyInstance(listenerType.getClassLoader(),new Class<?>[]{listenerType},(proxy,method,values)->{
            if(method.getName().equals("hashCode"))return System.identityHashCode(proxy);
            if(method.getName().equals("equals"))return proxy==values[0];
            if(method.getName().equals("toString"))return "SensorTimingOnly";
            if(method.getName().equals("onSensorChanged")) {
                Object event=values[0];Stats s=stats.get(sensorField.get(event));
                long timestamp=timeField.getLong(event),callback=(Long)now.invoke(null);
                synchronized(stats) {
                    if(s.previous!=0){long gap=timestamp-s.previous;s.maxGap=Math.max(s.maxGap,gap);if(gap>60000000L)s.gaps++;}
                    s.maxLag=Math.max(s.maxLag,callback-timestamp);s.previous=timestamp;s.previousCallback=callback;s.count++;
                }
            }
            return null;
        });
        Runtime.getRuntime().addShutdownHook(new Thread(()->{
            try{managerType.getMethod("unregisterListener",listenerType).invoke(manager,listener);}catch(Exception ignored){}
            String path=System.getenv("CLASSPATH");
            if(path!=null && path.matches("/data/local/tmp/chipdesign_sensor_[0-9a-f]{12}\\.zip"))new java.io.File(path).delete();
        }));
        Method register=managerType.getMethod("registerListener",listenerType,sensorType,int.class);
        for(Object sensor:stats.keySet())register.invoke(manager,listener,sensor,20000);
        System.out.println("{\"kind\":\"ready\",\"seconds\":45,\"channels\":"+stats.size()+"}");
        new Timer(true).scheduleAtFixedRate(new TimerTask(){int ticks;public void run(){
            ticks++;StringBuilder summary=new StringBuilder("{\"kind\":\"snapshot\",\"elapsed_s\":"+(ticks*5)+",\"sensors\":[");
            synchronized(stats){boolean first=true;for(Stats s:stats.values()){
                if(!first)summary.append(',');summary.append(s.json());first=false;
            }}
            System.out.println(summary.append("]}"));System.out.flush();
            if(System.out.checkError() || ticks>=9)System.exit(0);
        }},5000,5000);
        looper.getMethod("loop").invoke(null);
    }
}
