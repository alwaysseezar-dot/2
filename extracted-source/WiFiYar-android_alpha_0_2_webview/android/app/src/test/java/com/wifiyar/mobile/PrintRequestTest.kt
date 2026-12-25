package com.wifiyar.mobile

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PrintRequestTest {
    @Test
    fun onlyTheExactPrintAddressIsAPrintRequest() {
        assertTrue(PrintRequest.matches("wifiyar-print://page"))
        assertFalse(PrintRequest.matches("wifiyar-print://page/extra"))
        assertFalse(PrintRequest.matches("https://portal.example.com/admin/"))
        assertTrue(PrintRequest.SCRIPT.contains(PrintRequest.URL))
    }
}
