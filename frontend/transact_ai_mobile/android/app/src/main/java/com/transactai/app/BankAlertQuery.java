package com.transactai.app;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

/** Columns are Telephony.Sms.DATE, _ID and BODY. All values are selection arguments. */
final class BankAlertQuery {
    static final int PAGE_SIZE = 100;
    private static final String CANDIDATES =
            "date > ? AND date <= ? AND (body LIKE '%INR%' OR body LIKE '%Rs%' " +
            "OR body LIKE '%₹%' OR body LIKE '%rupee%') " +
            "AND (body NOT LIKE '%otp%' OR body LIKE '%never share %otp%' " +
            "OR body LIKE '%do not share %otp%')";
    private static final Pattern WARNING = Pattern.compile(
            "(?<=[.!;])\\s*(?:never|do not) share (?:your )?(?:otp|pin)(?:/(?:otp|pin))?(?: with anyone)?[.!]?$",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CODE = Pattern.compile("otp|\\b(?:pin\\d*|passcode|password|verification code)\\b",
            Pattern.CASE_INSENSITIVE);
    String where = CANDIDATES;
    String order = "date DESC, _id DESC";
    final List<String> args = new ArrayList<>();

    BankAlertQuery(long start, long now) {
        args.add(Long.toString(start));
        args.add(Long.toString(now));
    }

    void after(long date, long id) {
        where += " AND (date > ? OR (date = ? AND _id > ?))";
        order = "date ASC, _id ASC";
        args.add(Long.toString(date));
        args.add(Long.toString(date));
        args.add(Long.toString(id));
    }

    void pending(List<Number> ids) {
        if (ids == null || ids.isEmpty() || ids.size() > PAGE_SIZE) {
            throw new IllegalArgumentException();
        }
        StringBuilder filter = new StringBuilder(" AND _id IN (");
        for (Number id : ids) {
            if (filter.charAt(filter.length() - 1) != '(') filter.append(',');
            filter.append('?');
            args.add(Long.toString(id.longValue()));
        }
        where += filter.append(')').toString();
    }

    // Keep a cursor position even for rejected rows. No authentication text
    // is needed on the Flutter side. Dart independently checks the posting.
    static String withoutCodes(String body) {
        if (body == null || body.length() > 2048) return "";
        String text = WARNING.matcher(body.trim()).replaceFirst("");
        return CODE.matcher(text).find() ? "" : text;
    }
}
