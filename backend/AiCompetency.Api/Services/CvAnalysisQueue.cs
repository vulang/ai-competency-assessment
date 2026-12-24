using Microsoft.Extensions.Options;
using RabbitMQ.Client;
using RabbitMQ.Client.Events;

namespace AiCompetency.Api.Services;

/// <summary>Queue of predictions to compute. Messages carry a prediction ID and no CV data.</summary>
public interface ICvAnalysisQueue
{
    /// <summary>Returns once the broker has confirmed the message; throws when it cannot.</summary>
    Task PublishAsync(Guid predictionId, CancellationToken token);

    /// <summary>
    /// Delivers messages until cancelled or the connection is lost. A message is acknowledged after its
    /// handler ends, so one held by a stopped process is delivered again.
    /// </summary>
    Task ConsumeAsync(Func<Guid, CancellationToken, Task> handler, CancellationToken token);
}

/// <summary>A durable RabbitMQ queue with persistent messages.</summary>
public sealed class RabbitMqCvAnalysisQueue(IOptions<CvOptions> options) : ICvAnalysisQueue, IAsyncDisposable
{
    private readonly CvAnalysisOptions _options = options.Value.Analysis;
    private readonly SemaphoreSlim _publishLock = new(1, 1);
    private IConnection? _connection;
    private IChannel? _channel;

    private Task<IConnection> ConnectAsync(CancellationToken token) => new ConnectionFactory
    {
        Uri = new Uri(_options.QueueUrl), AutomaticRecoveryEnabled = false, RequestedConnectionTimeout = TimeSpan.FromSeconds(5)
    }.CreateConnectionAsync(token);

    private Task DeclareAsync(IChannel channel, CancellationToken token) =>
        channel.QueueDeclareAsync(_options.QueueName, durable: true, exclusive: false, autoDelete: false, cancellationToken: token);

    public async Task PublishAsync(Guid predictionId, CancellationToken token)
    {
        await _publishLock.WaitAsync(token);
        try
        {
            if (_channel is not { IsOpen: true })
            {
                await CloseAsync();
                _connection = await ConnectAsync(token);
                _channel = await _connection.CreateChannelAsync(
                    new CreateChannelOptions(publisherConfirmationsEnabled: true, publisherConfirmationTrackingEnabled: true), token);
                await DeclareAsync(_channel, token);
            }
            await _channel.BasicPublishAsync("", _options.QueueName, mandatory: true, new BasicProperties { Persistent = true },
                predictionId.ToByteArray(), token);
        }
        finally { _publishLock.Release(); }
    }

    public async Task ConsumeAsync(Func<Guid, CancellationToken, Task> handler, CancellationToken token)
    {
        var concurrency = (ushort)Math.Max(1, _options.Concurrency);
        await using var connection = await ConnectAsync(token);
        await using var channel = await connection.CreateChannelAsync(
            new CreateChannelOptions(false, false, consumerDispatchConcurrency: concurrency), token);
        await DeclareAsync(channel, token);
        await channel.BasicQosAsync(0, concurrency, false, token);
        var closed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        channel.ChannelShutdownAsync += (_, _) => { closed.TrySetResult(); return Task.CompletedTask; };
        var consumer = new AsyncEventingBasicConsumer(channel);
        consumer.ReceivedAsync += async (_, message) =>
        {
            if (message.Body.Length == 16) await handler(new Guid(message.Body.Span), token);
            await channel.BasicAckAsync(message.DeliveryTag, false, token);
        };
        await channel.BasicConsumeAsync(_options.QueueName, autoAck: false, consumer, token);
        await closed.Task.WaitAsync(token);
    }

    private async Task CloseAsync()
    {
        var (channel, connection) = (_channel, _connection);
        (_channel, _connection) = (null, null);
        try
        {
            if (channel != null) await channel.DisposeAsync();
            if (connection != null) await connection.DisposeAsync();
        }
        catch (Exception ex) when (ex is RabbitMQ.Client.Exceptions.RabbitMQClientException or IOException) { }
    }

    public async ValueTask DisposeAsync() => await CloseAsync();
}
