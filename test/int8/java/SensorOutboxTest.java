import org.chipdesign.sensorstream.SensorOutbox;

public final class SensorOutboxTest {
    public static void main(String[] args) throws Exception {
        SensorOutbox box=new SensorOutbox();
        float[] values={1,2,3};
        if(!box.offer(1,20000000,21000000,values))throw new AssertionError();
        values[0]=99;
        SensorOutbox.Sample first=box.poll(0);
        if(first.x!=1 || first.sequence!=1 || first.callback!=21000000)throw new AssertionError("Not a snapshot");
        for(int i=0;i<512;i++)if(!box.offer(4,i*20000000L,i*20000000L,values))throw new AssertionError();
        if(box.offer(4,0,0,values) || !box.overflowed() || box.peak()!=512)throw new AssertionError("Not bounded");
        for(int i=0;i<512;i++)if(box.poll(0).sequence!=i+1)throw new AssertionError("Order changed");
        if(box.poll(0)!=null)throw new AssertionError();
        System.out.println(first.line());
    }
}
