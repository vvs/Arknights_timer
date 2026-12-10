import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.SystemClock;
import java.io.DataInputStream;
import java.io.DataOutputStream;

/** Independent, bounded clock exchange. Only reads its own clock. */
public final class ClockEcho {
    public static void main(String[] args) throws Exception {
        if (args.length != 1 || !args[0].matches("clock-lab-[0-9a-f]{24}"))
            throw new IllegalArgumentException("fixture endpoint");
        LocalSocket socket = new LocalSocket();
        try {
            socket.connect(new LocalSocketAddress(args[0], LocalSocketAddress.Namespace.ABSTRACT));
            DataInputStream in = new DataInputStream(socket.getInputStream());
            DataOutputStream out = new DataOutputStream(socket.getOutputStream());
            for (int i = 1; i <= 600; i++) {
                long nonce = in.readLong();
                long recv = SystemClock.elapsedRealtimeNanos();
                if (nonce != i) throw new IllegalArgumentException("unexpected nonce");
                out.writeLong(nonce);
                out.writeLong(recv);
                out.writeLong(SystemClock.elapsedRealtimeNanos());
                out.flush();
            }
        } finally { socket.close(); }
        System.exit(0);
    }
}
