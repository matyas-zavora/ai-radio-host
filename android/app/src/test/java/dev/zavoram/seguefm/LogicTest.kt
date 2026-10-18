package dev.zavoram.seguefm

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.LocalDate
import java.time.ZoneId

class LogicTest {
    @Test fun wavRoundTripAndStreamingHeader() {
        val f = File.createTempFile("voice", ".wav")
        Sounds.write(f, Pcm(24000, FloatArray(2400) { if (it % 2 == 0) 0.5f else -0.5f }))
        val p = Sounds.read(f)
        assertEquals(24000, p.rate)
        assertEquals(2400, p.x.size)
        assertEquals(0.5f, p.x[0], 0.001f)
        // a voice engine that streams leaves the data size at 0: read what's there
        val b = f.readBytes()
        for (i in 40..43) b[i] = 0
        f.writeBytes(b)
        assertEquals(2400, Sounds.read(f).x.size)
    }

    @Test fun statsSummary() {
        val today = LocalDate.of(2026, 10, 18)
        fun at(day: LocalDate) = day.atTime(12, 0).atZone(ZoneId.systemDefault()).toEpochSecond()
        val ev = listOf(
            JSONObject().put("k", "played").put("t", at(today)).put("host", "Felix").put("type", "farewell"),
            JSONObject().put("k", "played").put("t", at(today.minusDays(3))).put("host", "Sunny"),
            JSONObject().put("k", "skipped").put("t", at(today)).put("why", "late"),
            JSONObject().put("k", "made").put("t", at(today)).put("cost", 0.01).put("model", "claude-sonnet-5").put("in", 900).put("out", 80),
            JSONObject().put("k", "air").put("t", at(today)).put("host", "Felix").put("s", 3600))
        val s = Stats.summary(ev, today)
        assertEquals(1, s.today)
        assertEquals(2, s.all)
        assertEquals(2, s.week)   // 18 Oct 2026 is a Sunday: the 15th is in the same week
        assertEquals(2.0 / 3, s.playedShare!!, 1e-9)
        assertEquals(1, s.reasons["Not ready in time"])
        assertEquals(1, s.hosts.getValue("Felix").farewell)
        assertEquals(3600.0, s.hosts.getValue("Felix").air, 0.0)
        assertTrue(s.monthEstimate > 0.01)
        assertEquals(intArrayOf(1, 1).toList(), s.days.getValue(today).toList())
    }
}

class KeyTest {
    @Test fun rsaKeyFromPrimesSigns() {
        val kp = java.security.KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
        val crt = kp.private as java.security.interfaces.RSAPrivateCrtKey
        fun bytes(b: java.math.BigInteger) = b.toByteArray().let { if (it.size > 128) it.copyOfRange(it.size - 128, it.size) else ByteArray(128 - it.size) + it }
        val der = PcImport.rsaKey(bytes(crt.primeP) + bytes(crt.primeQ))
        val key = java.security.KeyFactory.getInstance("RSA").generatePrivate(java.security.spec.PKCS8EncodedKeySpec(der))
        val sig = java.security.Signature.getInstance("SHA256withRSA").run { initSign(key); update("x".toByteArray()); sign() }
        val ok = java.security.Signature.getInstance("SHA256withRSA").run { initVerify(kp.public); update("x".toByteArray()); verify(sig) }
        assertTrue(ok)
    }
}

class UpdatesTest {
    @Test fun versions() {
        assertTrue(Updates.isNewer("v0.9.0", "0.4.0"))
        assertTrue(Updates.isNewer("v1.0", "0.9.9"))
        assertTrue(!Updates.isNewer("v0.4.0", "0.4.0"))
        assertTrue(!Updates.isNewer("v0.4.0", "0.10.0"))
        assertTrue(!Updates.isNewer("nightly", "0.4.0"))
    }
}
