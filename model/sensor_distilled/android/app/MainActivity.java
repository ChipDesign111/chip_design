package org.chipdesign.sensorstream;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** One explicit Start action; collection never starts just by installing. */
public final class MainActivity extends Activity {
    public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout layout=new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);layout.setPadding(32,48,32,32);
        TextView text=new TextView(this);text.setTextSize(19);
        text.setText("六轴只读采集\n\n只读取加速度计和陀螺仪，以50Hz通过加密Wi-Fi发到配对电脑。\n不读相册、文件、通讯录、位置、相机或麦克风。\n\n开始后可返回其他应用；通知栏可随时停止。最长30分钟。\n关闭电脑窗口也会停止采集。\n");
        layout.addView(text);
        final String config=getIntent().getStringExtra("config");
        Button start=new Button(this);start.setText(config==null?"请先在电脑端接USB启动配对":"开始本次采集并返回");
        start.setEnabled(config!=null);layout.addView(start);
        start.setOnClickListener(view -> {
            Intent intent=new Intent(this,SensorService.class);intent.putExtra("config",config);
            startForegroundService(intent);finish();
        });
        Button stop=new Button(this);stop.setText("停止采集");layout.addView(stop);
        stop.setOnClickListener(view -> {stopService(new Intent(this,SensorService.class));finish();});
        setContentView(layout);
    }
}
