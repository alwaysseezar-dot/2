package com.wifiyar.mobile

/** The panel's `window.print()` calls, turned into a navigation that the app can intercept (no JavaScript bridge). */
object PrintRequest {
    const val URL = "wifiyar-print://page"
    const val SCRIPT = "window.print=function(){window.location.href='$URL'};"

    fun matches(target: String): Boolean = target == URL
}
