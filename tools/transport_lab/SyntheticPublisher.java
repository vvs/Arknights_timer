import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.SystemClock;
import java.io.OutputStream;
import java.nio.ByteBuffer;

/** A bounded, standalone synthetic producer. Never reads other processes. */
public final class SyntheticPublisher {
    public static void main(String[] args) throws Exception {
        if (args.length != 4 || !args[0].matches("transport-lab-[0-9a-f]{24}"))
            throw new IllegalArgumentException("fixture endpoint");
        int hz = Integer.parseInt(args[1]), count = Integer.parseInt(args[2]);
        String mode = args[3];
        if (hz < 30 || hz > 120 || count < 2 || count > 60 * hz
                || !(mode.equals("normal") || mode.equals("stall") || mode.equals("partial")
                     || mode.equals("abort")))
            throw new IllegalArgumentException("fixture bounds");
        LocalSocket socket = new LocalSocket();
        try {
            socket.connect(new LocalSocketAddress(args[0], LocalSocketAddress.Namespace.ABSTRACT));
            OutputStream out = socket.getOutputStream();
            byte[] data = new byte[4911];
            ByteBuffer header = ByteBuffer.wrap(data);
            for (int i = 20; i < data.length; i++) data[i] = (byte)(i - 20);
            long start = SystemClock.elapsedRealtimeNanos();
            for (int i = 1; i <= count; i++) {
                long target = start + (i - 1L) * 1000000000L / hz;
                for (;;) {
                    long remaining = target - SystemClock.elapsedRealtimeNanos();
                    if (remaining <= 0) break;
                    Thread.sleep(remaining / 1000000L, (int)(remaining % 1000000L));
                }
                header.position(0);
                header.putInt(0x4c414231).putLong(i).putLong(SystemClock.elapsedRealtimeNanos());
                if (i == count && mode.equals("partial")) {
                    out.write(data, 0, 10); out.flush(); break;
                }
                out.write(data); out.flush();
                // Deliberate abnormal termination of this test-owned producer.
                if (i == count && mode.equals("abort")) System.exit(17);
            }
            if (mode.equals("stall")) Thread.sleep(300);
        } finally { socket.close(); }
        System.exit(0);
    }
}
