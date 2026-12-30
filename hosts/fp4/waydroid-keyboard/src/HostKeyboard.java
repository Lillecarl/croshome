package org.croshome.keyboard;

import android.inputmethodservice.InputMethodService;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.SurroundingText;
import java.nio.charset.StandardCharsets;

/**
 * An input method that draws nothing: the host's keyboard types.
 *
 * <p>Tells hwcomposer about each text field, which reports it to the compositor as text-input-v3,
 * and applies the edits that come back. Its view is empty and as high as the host's keyboard, so
 * an app makes room as for any Android keyboard.
 */
public class HostKeyboard extends InputMethodService implements HostConnection.Listener {
    /** UTF-16 units on each side of the cursor. A Wayland message holds 4000 bytes of text. */
    private static final int SURROUNDING = 600;

    // zwp_text_input_v3.content_hint
    private static final int HINT_COMPLETION = 0x1;
    private static final int HINT_SPELLCHECK = 0x2;
    private static final int HINT_AUTO_CAPITALIZATION = 0x4;
    private static final int HINT_UPPERCASE = 0x10;
    private static final int HINT_TITLECASE = 0x20;
    private static final int HINT_HIDDEN_TEXT = 0x40;
    private static final int HINT_SENSITIVE_DATA = 0x80;
    private static final int HINT_MULTILINE = 0x200;

    // zwp_text_input_v3.content_purpose
    private static final int PURPOSE_NORMAL = 0;
    private static final int PURPOSE_NUMBER = 3;
    private static final int PURPOSE_PHONE = 4;
    private static final int PURPOSE_URL = 5;
    private static final int PURPOSE_EMAIL = 6;
    private static final int PURPOSE_NAME = 7;
    private static final int PURPOSE_PASSWORD = 8;
    private static final int PURPOSE_PIN = 9;
    private static final int PURPOSE_DATE = 10;
    private static final int PURPOSE_TIME = 11;
    private static final int PURPOSE_DATETIME = 12;
    private static final int PURPOSE_TERMINAL = 13;

    // zwp_text_input_v3.change_cause
    private static final int CAUSE_INPUT_METHOD = 0;
    private static final int CAUSE_OTHER = 1;

    private HostConnection host;
    private View view;
    /**
     * The host's keyboard when it last showed, from the bottom of the window. A field opens with
     * it, before the host shows its keyboard and says how high it is.
     */
    private int lastHeight;
    /** The host said it shows no keyboard, not that it never said. */
    private boolean hidden;
    private boolean shown;
    private boolean composing;
    private boolean edited;

    @Override
    public void onCreate() {
        super.onCreate();
        host = new HostConnection(new Handler(Looper.getMainLooper()), this);
    }

    /** Android sees Waydroid's keyboard as a hardware one and hides input methods for it. */
    @Override
    public boolean onEvaluateInputViewShown() {
        super.onEvaluateInputViewShown();
        return true;
    }

    @Override
    public boolean onShowInputRequested(int flags, boolean configChange) {
        // A tap on the field that is already open. A keyboard that the user hid stays so until
        // the field ends, so end it.
        if (shown) {
            if (hidden) {
                host.sendEnd();
            }
            setHeight(lastHeight);
            sendField();
        }
        return true;
    }

    @Override
    public boolean onEvaluateFullscreenMode() {
        return false;
    }

    @Override
    public View onCreateInputView() {
        view = new View(this);
        view.setLayoutParams(
                new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0));
        return view;
    }

    @Override
    public void onHeight(int pixels) {
        hidden = pixels == 0;
        if (!hidden) {
            lastHeight = pixels;
        }
        if (shown) {
            setHeight(pixels);
        }
    }

    /** An input method's window ends above the navigation bar, which the host's keyboard covers. */
    private void setHeight(int pixels) {
        int bar = getSystemService(WindowManager.class).getCurrentWindowMetrics().getWindowInsets()
                .getInsetsIgnoringVisibility(WindowInsets.Type.navigationBars()).bottom;
        ViewGroup.LayoutParams params = view.getLayoutParams();
        params.height = Math.max(0, pixels - bar);
        view.setLayoutParams(params);
    }

    @Override
    public void onStartInputView(EditorInfo info, boolean restarting) {
        super.onStartInputView(info, restarting);
        setHeight(lastHeight);
        shown = true;
        composing = false;
        sendField();
    }

    @Override
    public void onFinishInputView(boolean finishingInput) {
        super.onFinishInputView(finishingInput);
        shown = false;
        composing = false;
        host.sendEnd();
    }

    @Override
    public void onUpdateSelection(
            int oldStart, int oldEnd, int start, int end, int composeStart, int composeEnd) {
        super.onUpdateSelection(oldStart, oldEnd, start, end, composeStart, composeEnd);
        if (!shown) {
            return;
        }
        int cause = edited ? CAUSE_INPUT_METHOD : CAUSE_OTHER;
        edited = false;
        Around around = around();
        host.sendSurrounding(cause, around.cursor, around.anchor, around.text);
    }

    @Override
    public void onConnected() {
        if (shown) {
            sendField();
        }
    }

    private void sendField() {
        EditorInfo info = getCurrentInputEditorInfo();
        if (info == null) {
            return;
        }
        Around around = around();
        host.sendField(hint(info.inputType), purpose(info.inputType), CAUSE_OTHER,
                around.cursor, around.anchor, around.text);
    }

    @Override
    public void onEdit(int before, int after, String commit, String preedit) {
        InputConnection connection = getCurrentInputConnection();
        if (!shown || connection == null) {
            return;
        }
        edited = true;
        // The host's return key: the field's action such as search, or Enter where the field
        // takes new lines. A key press from the host instead is a hardware key, after which
        // Android leaves touch mode and an app that drops the focus gets it straight back.
        if (commit.equals("\n") && before == 0 && after == 0 && preedit.isEmpty()) {
            if (composing) {
                connection.finishComposingText();
                composing = false;
            }
            sendKeyChar('\n');
            return;
        }
        connection.beginBatchEdit();
        if (before > 0 || after > 0) {
            if (composing) {
                connection.setComposingText("", 1);
                connection.finishComposingText();
                composing = false;
            }
            // A character is at least one byte, so these hold all that is deleted.
            CharSequence left = connection.getTextBeforeCursor(before, 0);
            CharSequence right = connection.getTextAfterCursor(after, 0);
            connection.deleteSurroundingText(
                    left == null ? 0 : unitsAtEnd(left.toString(), before),
                    right == null ? 0 : unitsAtStart(right.toString(), after));
        }
        if (!commit.isEmpty()) {
            connection.commitText(commit, 1);
            composing = false;
        }
        if (!preedit.isEmpty() || composing) {
            connection.setComposingText(preedit, 1);
            composing = !preedit.isEmpty();
        }
        connection.endBatchEdit();
    }

    /** The UTF-16 units that the last {@code bytes} UTF-8 bytes of {@code text} are. */
    private static int unitsAtEnd(String text, int bytes) {
        int at = text.length();
        while (at > 0 && bytes > 0) {
            int point = text.codePointBefore(at);
            bytes -= utf8Length(point);
            at -= Character.charCount(point);
        }
        return text.length() - at;
    }

    private static int unitsAtStart(String text, int bytes) {
        int at = 0;
        while (at < text.length() && bytes > 0) {
            int point = text.codePointAt(at);
            bytes -= utf8Length(point);
            at += Character.charCount(point);
        }
        return at;
    }

    private static int utf8Length(int point) {
        return point < 0x80 ? 1 : point < 0x800 ? 2 : point < 0x10000 ? 3 : 4;
    }

    private static final class Around {
        static final Around NONE = new Around("", HostConnection.NO_TEXT, HostConnection.NO_TEXT);
        final String text;
        final int cursor;
        final int anchor;

        Around(String text, int cursor, int anchor) {
            this.text = text;
            this.cursor = cursor;
            this.anchor = anchor;
        }
    }

    /** The text around the cursor, offsets in UTF-8 bytes. A password's text stays in Android. */
    private Around around() {
        InputConnection connection = getCurrentInputConnection();
        EditorInfo info = getCurrentInputEditorInfo();
        if (connection == null || info == null
                || info.inputType == InputType.TYPE_NULL || isPassword(info.inputType)) {
            return Around.NONE;
        }
        SurroundingText found = connection.getSurroundingText(SURROUNDING, SURROUNDING, 0);
        if (found == null) {
            return Around.NONE;
        }
        String text = found.getText().toString();
        return new Around(text, utf8Length(text, found.getSelectionEnd()),
                utf8Length(text, found.getSelectionStart()));
    }

    private static int utf8Length(String text, int end) {
        return text.substring(0, end).getBytes(StandardCharsets.UTF_8).length;
    }

    private static boolean isPassword(int type) {
        int variation = type & InputType.TYPE_MASK_VARIATION;
        switch (type & InputType.TYPE_MASK_CLASS) {
            case InputType.TYPE_CLASS_NUMBER:
                return variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD;
            case InputType.TYPE_CLASS_TEXT:
                return variation == InputType.TYPE_TEXT_VARIATION_PASSWORD
                        || variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
                        || variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD;
            default:
                return false;
        }
    }

    private static int purpose(int type) {
        int variation = type & InputType.TYPE_MASK_VARIATION;
        switch (type & InputType.TYPE_MASK_CLASS) {
            case InputType.TYPE_NULL:
                return PURPOSE_TERMINAL;
            case InputType.TYPE_CLASS_NUMBER:
                return isPassword(type) ? PURPOSE_PIN : PURPOSE_NUMBER;
            case InputType.TYPE_CLASS_PHONE:
                return PURPOSE_PHONE;
            case InputType.TYPE_CLASS_DATETIME:
                return variation == InputType.TYPE_DATETIME_VARIATION_DATE ? PURPOSE_DATE
                        : variation == InputType.TYPE_DATETIME_VARIATION_TIME ? PURPOSE_TIME
                        : PURPOSE_DATETIME;
            default:
                break;
        }
        if (isPassword(type)) {
            return PURPOSE_PASSWORD;
        }
        switch (variation) {
            case InputType.TYPE_TEXT_VARIATION_URI:
                return PURPOSE_URL;
            case InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS:
            case InputType.TYPE_TEXT_VARIATION_WEB_EMAIL_ADDRESS:
                return PURPOSE_EMAIL;
            case InputType.TYPE_TEXT_VARIATION_PERSON_NAME:
                return PURPOSE_NAME;
            default:
                return PURPOSE_NORMAL;
        }
    }

    private static int hint(int type) {
        if (isPassword(type)) {
            boolean visible = (type & InputType.TYPE_MASK_VARIATION)
                    == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD;
            return HINT_SENSITIVE_DATA | (visible ? 0 : HINT_HIDDEN_TEXT);
        }
        if ((type & InputType.TYPE_MASK_CLASS) != InputType.TYPE_CLASS_TEXT) {
            return 0;
        }
        int hint = 0;
        if ((type & InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS) == 0) {
            hint |= HINT_COMPLETION | HINT_SPELLCHECK;
        }
        if ((type & InputType.TYPE_TEXT_FLAG_CAP_SENTENCES) != 0) {
            hint |= HINT_AUTO_CAPITALIZATION;
        }
        if ((type & InputType.TYPE_TEXT_FLAG_CAP_WORDS) != 0) {
            hint |= HINT_TITLECASE;
        }
        if ((type & InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS) != 0) {
            hint |= HINT_UPPERCASE;
        }
        if ((type & InputType.TYPE_TEXT_FLAG_MULTI_LINE) != 0) {
            hint |= HINT_MULTILINE;
        }
        return hint;
    }
}
