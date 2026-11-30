package org.chipdesign.sensorstream;

import java.util.Locale;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;

/** Callback only copies values. The network worker owns serialization and I/O. */
public final class SensorOutbox {
    public static final class Sample {
        public final int type;
        public final long time,callback,sequence;
        public final float x,y,z;
        private Sample(int type,long time,long callback,long sequence,float[] values) {
            this.type=type;this.time=time;this.callback=callback;this.sequence=sequence;
            x=values[0];y=values[1];z=values[2];
        }
        public String line() {
            return String.format(Locale.US,
                "{\"kind\":\"sensor\",\"type\":%d,\"time_ns\":%d,\"callback_ns\":%d,\"seq\":%d,\"values\":[%.9g,%.9g,%.9g]}",
                type,time,callback,sequence,x,y,z);
        }
    }
    private final ArrayBlockingQueue<Sample> samples=new ArrayBlockingQueue<>(512);
    private volatile long accel,gyro;
    private volatile int peak;
    private volatile boolean overflow;

    public boolean offer(int type,long time,long callback,float[] values) {
        if((type!=1 && type!=4) || values.length<3) throw new IllegalArgumentException("Invalid physical sample");
        long sequence=(type==1)?++accel:++gyro;
        boolean accepted=samples.offer(new Sample(type,time,callback,sequence,values));
        if(!accepted)overflow=true;
        peak=Math.max(peak,samples.size());
        return accepted;
    }
    public Sample poll(long milliseconds) throws InterruptedException {
        return samples.poll(milliseconds,TimeUnit.MILLISECONDS);
    }
    public boolean overflowed() {return overflow;}
    public int peak() {return peak;}
    public long accelCount() {return accel;}
    public long gyroCount() {return gyro;}
}
