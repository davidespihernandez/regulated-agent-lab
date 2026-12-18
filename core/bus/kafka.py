"""Thin helpers over aiokafka: create topics, and start a producer or consumer."""

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError

from core.bus.messages import ALL_TOPICS, BOOTSTRAP, Envelope

PARTITIONS = 3  # a topic is split in partitions; a consumer group shares them between its members


async def ensure_topics() -> None:
    """Create the topics if they do not exist (Redpanda does not auto-create them)."""
    admin = AIOKafkaAdminClient(bootstrap_servers=BOOTSTRAP)
    await admin.start()
    try:
        for name in ALL_TOPICS:
            try:
                await admin.create_topics([NewTopic(name, num_partitions=PARTITIONS, replication_factor=1)])
            except TopicAlreadyExistsError:
                pass
    finally:
        await admin.close()


async def start_producer() -> AIOKafkaProducer:
    producer = AIOKafkaProducer(bootstrap_servers=BOOTSTRAP)
    await producer.start()
    return producer


async def publish(producer: AIOKafkaProducer, topic: str, env: Envelope) -> None:
    # key=correlation_id: every message of one question goes to the same partition, so it keeps its order.
    await producer.send_and_wait(topic, env.encode(), key=env.correlation_id.encode())


async def start_consumer(*topics: str, group_id: str, from_start: bool) -> AIOKafkaConsumer:
    """from_start=True: a durable worker, it must not lose messages sent while it was down.
    from_start=False: an observer that only wants what happens from now on."""
    consumer = AIOKafkaConsumer(
        *topics,
        bootstrap_servers=BOOTSTRAP,
        group_id=group_id,
        enable_auto_commit=False,  # we commit by hand, only after the work is done
        auto_offset_reset="earliest" if from_start else "latest",
    )
    await consumer.start()
    if not from_start:
        await consumer.seek_to_end()  # fix the position NOW, so nothing sent after this call is missed
    return consumer
