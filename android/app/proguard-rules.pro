# The Anthropic SDK, OkHttp and Jackson ship their own rules (META-INF/proguard); add ours here
# only when a release build breaks something the debug build doesn't.

# Google's QR scanner (ML Kit) builds its parts by name; shrinking them crashed the scan.
-keep class com.google.mlkit.** { *; }
-keep class com.google.android.gms.internal.mlkit_code_scanner.** { *; }
