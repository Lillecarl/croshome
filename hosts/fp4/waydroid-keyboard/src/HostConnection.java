package org.croshome.keyboard;

import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.Handler;
import android.os.Process;
import android.util.Log;
import java.io.DataInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;

/**
 * The socket to hwcomposer, whose TextInput.cpp describes the frames.
 *
 * <p>Send and listen on the handler's thread. Connects again when hwcomposer restarts.
 */
final class HostConnection {
    static final int NO_TEXT = -1;

    interface Listener {
        void onConnected();

        /** Deletes this many UTF-8 bytes around the cursor, then types. */
        void onEdit(int before, int after, String commit, String preedit);

        /** The host's keyboard covers this much of the window's bottom, 0 while hidden. */
        void onHeight(int pixels);
    }

    private static final String TAG = "HostKeyboard";
    private static final String SOCKET = "waydroid.text_input";
    private static final int RECONNECT_MS = 1000;
    private static final int MAX_FRAME = 64 * 1024;

    private static final byte OP_FIELD = 1;
    private static final byte OP_SURROUNDING = 2;
    private static final byte OP_END = 3;
    private static final byte OP_EDIT = 1;
    private static final byte OP_HEIGHT = 2;

    private final Handler handler;
    private final Listener listener;
    private volatile LocalSocket socket;

    HostConnection(Handler handler, Listener listener) {
        this.handler = handler;
        this.listener = listener;
        Thread thread = new Thread(this::run, "hwcomposer");
        thread.setDaemon(true);
        thread.start();
    }

    void sendField(int hint, int purpose, int cause, int cursor, int anchor, String text) {
        byte[] bytes = text.getBytes(StandardCharsets.UTF_8);
        ByteBuffer frame = frame(OP_FIELD, 24 + bytes.length);
        frame.putInt(hint).putInt(purpose);
        send(putSurrounding(frame, cause, cursor, anchor, bytes));
    }

    void sendSurrounding(int cause, int cursor, int anchor, String text) {
        byte[] bytes = text.getBytes(StandardCharsets.UTF_8);
        send(putSurrounding(frame(OP_SURROUNDING, 16 + bytes.length), cause, cursor, anchor, bytes));
    }

    void sendEnd() {
        send(frame(OP_END, 0));
    }

    private static ByteBuffer frame(byte op, int size) {
        ByteBuffer frame = ByteBuffer.allocate(5 + size).order(ByteOrder.LITTLE_ENDIAN);
        return frame.putInt(1 + size).put(op);
    }

    private static ByteBuffer putSurrounding(
            ByteBuffer frame, int cause, int cursor, int anchor, byte[] text) {
        return frame.putInt(cause).putInt(cursor).putInt(anchor).putInt(text.length).put(text);
    }

    private void send(ByteBuffer frame) {
        LocalSocket current = socket;
        if (current == null) {
            return;
        }
        try {
            current.getOutputStream().write(frame.array());
        } catch (IOException e) {
            Log.w(TAG, "cannot write to hwcomposer", e);
        }
    }

    private void run() {
        while (true) {
            try (LocalSocket next = new LocalSocket()) {
                next.connect(new LocalSocketAddress(SOCKET));
                int uid = next.getPeerCredentials().getUid();
                if (uid != Process.SYSTEM_UID && uid != Process.ROOT_UID) {
                    throw new IOException("the socket belongs to uid " + uid);
                }
                socket = next;
                handler.post(listener::onConnected);
                read(new DataInputStream(next.getInputStream()));
            } catch (IOException e) {
                Log.i(TAG, "no hwcomposer: " + e.getMessage());
            }
            socket = null;
            try {
                Thread.sleep(RECONNECT_MS);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void read(DataInputStream in) throws IOException {
        while (true) {
            int size = Integer.reverseBytes(in.readInt());
            if (size < 1 || size > MAX_FRAME) {
                throw new IOException("a frame of " + size + " bytes");
            }
            byte[] bytes = new byte[size];
            in.readFully(bytes);
            ByteBuffer frame = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN);
            byte op = frame.get();
            if (op == OP_HEIGHT) {
                int pixels = frame.getInt();
                handler.post(() -> listener.onHeight(pixels));
            }
            if (op != OP_EDIT) {
                continue;
            }
            int before = frame.getInt();
            int after = frame.getInt();
            String commit = string(frame);
            String preedit = string(frame);
            handler.post(() -> listener.onEdit(before, after, commit, preedit));
        }
    }

    private static String string(ByteBuffer frame) {
        byte[] bytes = new byte[frame.getInt()];
        frame.get(bytes);
        return new String(bytes, StandardCharsets.UTF_8);
    }
}
